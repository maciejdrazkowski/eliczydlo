"""Testy `bank.dopasowanie` — zadanie: program proponuje,
nie rozstrzyga. Próg pewności konserwatywny — patrz README.md modułu
bank i docstring `bank.dopasowanie`."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import vat_kasowy as vat_kasowy_uslugi
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu
from tests.test_vat_rr_uslugi import cfg as cfg_rr
from tests.test_vat_rr_uslugi import conn as conn_rr


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _rachunek_wlasny(conn: sqlite3.Connection, iban: str, waluta: str | None) -> None:
    """Rachunek własny w kartotece: to z niego program bierze walutę wyciągu."""
    conn.execute(
        """
        INSERT INTO rachunek_bankowy
            (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
             nazwa_banku, waluta, zrodlo, aktywny, domyslny)
        VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, ?, 'recznie', 1, 0)
        """,
        (iban, waluta),
    )
    conn.commit()


def _dodaj_fakture_sprzedazy(
    conn: sqlite3.Connection,
    *,
    numer: str = "FV/2026/1",
    status: str = "przyjeta",
    data: str = "2026-09-05",
    nabywca_nazwa: str = "Gmina Testowa",
    pozycje: tuple[tuple[str, str, str], ...] = (("23", "1000.00", "230.00"),),
    koryguje: int | None = None,
    waluta: str = "PLN",
) -> int:
    """Wariant LOKALNY, celowo inny niż `tests.test_rejestr_vat_model`:
    tamten hardkoduje netto/vat/brutto NAGŁÓWKA na '0' (bo `rejestr_vat`
    czyta wyłącznie z `pozycja_faktury_sprzedazy`) — `bank.dopasowanie` i
    `bank.rozrachunki` dopasowują właśnie po `faktura_sprzedazy.brutto`
    nagłówka, więc ten wariant wypełnia go prawdziwą sumą pozycji.

    `koryguje` — id faktury korygowanej; numer wtedy w serii FK, a
    `pozycje` niosą RÓŻNICĘ (nagłówek korekty to różnice, jak w FA(3) KOR)."""
    seria = numer.split("/")[0]
    rok = int(numer.split("/")[1])
    nr_w_roku = int(numer.split("/")[2])
    netto_suma = sum((Decimal(n) for _, n, _ in pozycje), Decimal("0"))
    vat_suma = sum((Decimal(v) for _, _, v in pozycje), Decimal("0"))
    brutto_suma = netto_suma + vat_suma
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, seria, koryguje_fakture_id, typ_korekty,
            waluta
        ) VALUES (?, ?, ?, ?, ?, '1122003017', '1111111111', ?, 'ul. Testowa 1',
                  'vat', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            numer, rok, nr_w_roku, data, data, nabywca_nazwa, str(netto_suma), str(vat_suma), str(brutto_suma), status,
            seria, koryguje, None if koryguje is None else 2, waluta,
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    for lp, (stawka, netto, vat) in enumerate(pozycje, start=1):
        brutto = str(Decimal(netto) + Decimal(vat))
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, ?, 'Usługa programistyczna', '1', 'szt', ?, ?, ?, ?, ?)
            """,
            (faktura_id, lp, netto, netto, stawka, vat, brutto),
        )
    conn.commit()
    return faktura_id


def _dodaj_pozycje(conn, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-05",
        kwota=Decimal("1230.00"),
        opis="",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    pozycja = bank_model.PozycjaWyciagu(**domyslne)
    raport = bank_model.importuj(conn, [pozycja])
    return raport.zaimportowane[0]


def test_brak_dopasowania_gdy_waluta_rachunku_nieznana(conn):
    # NULL waluty rachunku to nie PLN: program nie zgaduje i nie dopasowuje.
    _rachunek_wlasny(conn, "PL99", None)
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(
        conn, rachunek_wlasny="PL99", kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1"
    )

    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


def test_powod_braku_gdy_rachunek_bez_waluty_w_kartotece(conn):
    _rachunek_wlasny(conn, "PL99", None)
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, rachunek_wlasny="PL99", kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    raport = dop.dopasuj_wszystkie(conn)

    assert [w.kandydat for w in raport.do_przejrzenia] == [None]
    assert "nie ma waluty" in raport.do_przejrzenia[0].powod_braku


def test_powod_braku_gdy_rachunku_nie_ma_w_kartotece(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, rachunek_wlasny="PL98", kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    raport = dop.dopasuj_wszystkie(conn)

    assert "nie ma w kartotece" in raport.do_przejrzenia[0].powod_braku


def test_ustawienie_waluty_rachunku_bez_waluty_odblokowuje_dopasowanie(conn):
    from eliczydlo.bank import rachunki as bank_rachunki

    _rachunek_wlasny(conn, "PL99", None)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),)
    )
    pozycja_id = _dodaj_pozycje(
        conn, rachunek_wlasny="PL99", kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1"
    )
    assert dop.dopasuj_pozycje(conn, pozycja_id) is None

    rachunek_id = conn.execute("SELECT id FROM rachunek_bankowy WHERE iban = 'PL99'").fetchone()[0]
    bank_rachunki.ustaw_walute_rachunku(conn, rachunek_id, "PLN")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.faktura_id == faktura_id

    # Znanej waluty nie zmienia się w miejscu: dopasowania liczono w PLN.
    with pytest.raises(BankError, match="ma już walutę PLN"):
        bank_rachunki.ustaw_walute_rachunku(conn, rachunek_id, "EUR")


def test_faktura_w_obcej_walucie_nie_dopasowana_do_rachunku_pln(conn):
    # Kwota wyciągu w PLN nie jest kwotą faktury w EUR, nawet przy tym samym brutto.
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("0 WDT", "1000.00", "0.00"),), waluta="EUR"
    )
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1000.00"), opis="Zaplata za FV/2026/1")

    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


def test_faktura_eur_dopasowana_do_rachunku_eur_po_kwocie_w_walucie(conn):
    _rachunek_wlasny(conn, "DE89370400440532013000", "EUR")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("0 WDT", "1000.00", "0.00"),), waluta="EUR"
    )
    pozycja_id = _dodaj_pozycje(
        conn,
        rachunek_wlasny="DE89370400440532013000",
        kwota=Decimal("1000.00"),
        opis="Zaplata za FV/2026/1",
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.faktura_id == faktura_id
    assert kandydat.pewnosc == "pewne"


# --- sprzedaż (wpłaty) ---


def test_pewne_gdy_numer_faktury_w_opisie_i_kwota_zgodna(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1 dziekuje")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert kandydat.typ == "sprzedaz"
    assert kandydat.faktura_id == faktura_id


def test_niepewne_gdy_tylko_kwota_pasuje_bez_numeru_w_opisie(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "nie wystąpił w opisie" in kandydat.powod


def test_niepewne_gdy_numer_w_opisie_ale_kwota_niezgodna(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="Zaplata za FV/2026/1 czesciowa")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "nie zgadza się" in kandydat.powod


def test_niepewne_gdy_kilka_faktur_pasuje_ta_sama_kwota(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez numeru")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"


def test_brak_kandydata_gdy_nic_nie_pasuje(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("999999.00"), opis="cos zupelnie innego")

    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


def test_faktura_robocza_nie_jest_kandydatem(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", status="robocza", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


# --- faktura korygująca (seria FK, migracja 0041) ---


def _faktura_i_korekta(conn, roznica: tuple[str, str] = ("300.00", "69.00")) -> tuple[int, int]:
    """Orion: FV/2026/2 na 738,00 zł i korekta FK/2026/1
    in plus o 369,00 zł brutto (+300 netto, +69 VAT). `roznica` (netto,
    VAT) z minusem daje korektę in minus."""
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-10-03", pozycje=(("23", "600.00", "138.00"),))
    fk = _dodaj_fakture_sprzedazy(conn, numer="FK/2026/1", data="2026-10-19", pozycje=(("23", *roznica),), koryguje=fv)
    return fv, fk


@pytest.mark.parametrize("opis", ["Zaplata FK/2026/1", "korekta fk 2026-1", "FK-2026/01 doplata"])
def test_pewne_gdy_numer_korekty_w_opisie_i_kwota_zgodna(conn, opis):
    _, fk = _faktura_i_korekta(conn)
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis=opis)

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert kandydat.faktura_id == fk
    assert kandydat.numer == "FK/2026/1"


def test_faktura_skorygowana_nadal_pewna_na_wlasna_kwote(conn):
    fv, _ = _faktura_i_korekta(conn)
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("738.00"), opis="FV/2026/2")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert kandydat.faktura_id == fv


@pytest.mark.parametrize("opis", ["FV/2026/2", "FV/2026/2 FK/2026/1", "FK/2026/1"])
def test_wplata_rowna_sumie_faktury_i_korekty_jest_niepewna_z_podpowiedzia(conn, opis):
    """Jedna wpłata 1107,00 zł za fakturę i korektę: automat jej nie
    przypisuje (pozycja wyciągu wskazuje jedną fakturę, scalenie należności
    czeka na), ale mówi, że kwota to suma obu."""
    fv, _ = _faktura_i_korekta(conn)
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1107.00"), opis=opis)

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.faktura_id == fv
    assert "równa sumie faktury i korekty" in kandydat.powod
    assert "FV/2026/2 (738.00) + FK/2026/1 (369.00)" in kandydat.powod

    raport = dop.dopasuj_wszystkie(conn)
    assert raport.dopasowane_automatycznie == ()
    assert [w.pozycja_id for w in raport.do_przejrzenia] == [pozycja_id]


def test_kwota_inna_niz_suma_z_korekta_zostaje_niezgodna(conn):
    _faktura_i_korekta(conn)
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1000.00"), opis="FV/2026/2")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "nie zgadza się z brutto faktury (738.00)" in kandydat.powod


def test_suma_z_korekta_wygrywa_z_obca_faktura_o_tej_samej_kwocie(conn):
    """Obca faktura na 1107,00 zł nie może przejąć
    podpowiedzi, gdy tytuł przelewu wskazuje fakturę i korektę."""
    fv, _ = _faktura_i_korekta(conn)
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/5", pozycje=(("23", "900.00", "207.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1107.00"), opis="FV/2026/2 FK/2026/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.faktura_id == fv
    assert "równa sumie faktury i korekty" in kandydat.powod


def test_brak_podpowiedzi_sumy_gdy_korekta_oplacona_osobno(conn):
    _faktura_i_korekta(conn)
    _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis="FK/2026/1", data_waluty="2026-10-20")
    assert len(dop.dopasuj_wszystkie(conn).dopasowane_automatycznie) == 1
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1107.00"), opis="FV/2026/2", data_waluty="2026-10-21")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "sumie" not in kandydat.powod
    assert "nie zgadza się z brutto faktury (738.00)" in kandydat.powod


@pytest.mark.parametrize("opis", ["FV/2026/2", "FK/2026/1"])
def test_korekta_in_minus_wplata_po_korekcie_jest_niepewna_z_podpowiedzia(conn, opis):
    """FV 738,00 zł i FK −369,00 zł: wpłata 369,00 zł to suma obu, nigdy
    `pewne` dla korekty (jej brutto jest ujemne)."""
    fv, _ = _faktura_i_korekta(conn, roznica=("-300.00", "-69.00"))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis=opis)

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.faktura_id == fv
    assert "FV/2026/2 (738.00) + FK/2026/1 (-369.00)" in kandydat.powod


def test_korekta_in_minus_wplata_pelnej_kwoty_faktury_jest_pewna(conn):
    fv, _ = _faktura_i_korekta(conn, roznica=("-300.00", "-69.00"))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("738.00"), opis="FV/2026/2")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert kandydat.faktura_id == fv


def test_kilka_faktur_z_opisu_o_tej_samej_kwocie_nazywa_numery(conn):
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("23", "300.00", "69.00"),))
    _dodaj_fakture_sprzedazy(conn, numer="FK/2026/1", pozycje=(("23", "300.00", "69.00"),), koryguje=fv)
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis="FV/2026/2 FK/2026/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.powod == "więcej niż jedna faktura z opisu pasuje kwotą: FV/2026/2, FK/2026/1"


def test_seria_sklejona_z_poprzedzajacym_znakiem_nie_jest_numerem(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="XFV/2026/1")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "nie wystąpił w opisie" in kandydat.powod


# --- zakup (zapłaty dostawcom) ---


def test_pewne_zakup_gdy_numer_faktury_dostawcy_w_opisie(conn):
    # Faktura wystawiona przed zapłatą (2026-09-05): pewność wymaga, by płatność była po wystawieniu.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-01")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FAKT/555/2026' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/555/2026")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert kandydat.typ == "zakup"
    assert kandydat.faktura_id == faktura_id


def test_niepewne_zakup_gdy_sam_nip_dostawcy_w_opisie(conn):
    """Dawniej sam NIP dawał 'pewne' (test utrwalał błąd, R015#1, C001#8). Bez numeru faktury i bez numeru KSeF
    w opisie NIP dostawcy nie mówi, której z jego faktur płacimy, więc to tylko 'niepewne'."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc dla dostawcy NIP 1112223344")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.typ == "zakup"
    assert kandydat.faktura_id == faktura_id
    assert "sam NIP nie wystarcza" in kandydat.powod


def test_niepewne_zakup_gdy_tylko_kwota_pasuje(conn):
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew wychodzacy")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"


def test_kwota_zero_nie_ma_kandydata(conn):
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("0.00"), opis="korekta")
    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


def test_faktura_juz_dopasowana_nie_jest_kandydatem_dla_drugiej_wplaty(conn):
    """Druga wpłata o identycznej kwocie i tytule (np. omyłkowa podwójna
    zapłata) NIE może po cichu zaklaimować tej samej faktury jeszcze raz —
    musi trafić do ręcznego przejrzenia (patrz komentarz w `_dopasuj_sprzedaz`)."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pierwsza_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-09-01")
    druga_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-09-02")

    pierwszy_kandydat = dop.dopasuj_pozycje(conn, pierwsza_id)
    assert pierwszy_kandydat is not None and pierwszy_kandydat.pewnosc == "pewne"
    kolumna = "faktura_sprzedazy_id"
    conn.execute(f"UPDATE wyciag_pozycja SET {kolumna} = ? WHERE id = ?", (pierwszy_kandydat.faktura_id, pierwsza_id))
    conn.commit()

    drugi_kandydat = dop.dopasuj_pozycje(conn, druga_id)
    # Nie 'pewne' (nie zaklaimowano po cichu po raz drugi) — ale program
    # NADAL zgłasza to jako 'niepewne' do ręcznego przejrzenia, z jawnym
    # wyjaśnieniem DLACZEGO ("faktura już przypisana"), bo to realna
    # informacja (możliwa podwójna zapłata), nie szum do wyciszenia.
    assert drugi_kandydat is not None
    assert drugi_kandydat.pewnosc == "niepewne"
    assert "już przypisana" in drugi_kandydat.powod


def test_faktura_zakupu_juz_dopasowana_jest_zgloszona_jako_podwojna_platnosc(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-08-25")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FAKT/1/2026' WHERE id = ?", (faktura_id,))
    conn.commit()
    pierwsza_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/1/2026", data_waluty="2026-09-01")
    druga_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/1/2026", data_waluty="2026-09-02")

    pierwszy_kandydat = dop.dopasuj_pozycje(conn, pierwsza_id)
    assert pierwszy_kandydat is not None and pierwszy_kandydat.pewnosc == "pewne"
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (pierwszy_kandydat.faktura_id, pierwsza_id))
    conn.commit()

    # Ta sama faktura zakupu nie jest zaklaimowana po cichu, ale druga płatność idzie do przejrzenia
    # z ostrzeżeniem o możliwej podwójnej zapłacie (tak jak przy sprzedaży).
    drugi_kandydat = dop.dopasuj_pozycje(conn, druga_id)
    assert drugi_kandydat is not None
    assert drugi_kandydat.pewnosc == "niepewne"
    assert drugi_kandydat.faktura_id == faktura_id
    assert "możliwa podwójna zapłata" in drugi_kandydat.powod


def test_zaplacona_faktura_z_numerem_w_opisie_nie_zastepuje_kandydata_z_kwota(conn):
    """Faktura A „10/2026” jest już zapłacona (przypisana), faktura B „FV 55” na 500,00 zł czeka. Przelew
    -500,00 zł z tytułem „czynsz 10/2026” pasuje kwotą do B, a numer A stoi tylko w tytule. Kandydatem ma być B
    (niepewne, bo potwierdzenia tylko kwotą), a ostrzeżenie o możliwej podwójnej zapłacie A idzie do powodu."""
    zaplacona_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = '10/2026' WHERE id = ?", (zaplacona_id,))
    conn.commit()
    wplata_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc za 10/2026", data_waluty="2026-09-01")
    pierwszy = dop.dopasuj_pozycje(conn, wplata_id)
    assert pierwszy is not None and pierwszy.faktura_id == zaplacona_id
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (zaplacona_id, wplata_id))
    conn.commit()

    nieoplacona_id = _dodaj_fakture_zakupu(
        conn, netto="500.00", vat="0.00", nr_ksef="9999999999-20260905-ABCDEF654321-A1"
    )
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FV 55' WHERE id = ?", (nieoplacona_id,))
    conn.commit()
    czynsz_id = _dodaj_pozycje(conn, kwota=Decimal("-500.00"), opis="czynsz 10/2026", data_waluty="2026-10-05")

    kandydat = dop.dopasuj_pozycje(conn, czynsz_id)
    assert kandydat is not None
    assert kandydat.faktura_id == nieoplacona_id
    assert kandydat.pewnosc == "niepewne"
    assert "możliwa podwójna zapłata" in kandydat.powod
    assert "10/2026" in kandydat.powod


def test_oplacona_faktura_innego_dostawcy_o_tym_samym_numerze_nie_odbiera_pewnosci(conn):
    """Dostawca A ma opłaconą fakturę „1/09/2026” na 1230,00 zł, dostawca B otwartą o tym samym numerze na 500,00 zł.
    Przelew 500,00 zł z numerem w tytule to zapłata dla B: numer i kwota pasują, więc „pewne” i bez ostrzeżenia."""
    oplacona_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    otwarta_id = _dodaj_fakture_zakupu(
        conn, netto="500.00", vat="0.00", nr_ksef="9999999999-20260905-ABCDEF654321-A1"
    )
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = '1/09/2026' WHERE id IN (?, ?)", (oplacona_id, otwarta_id))
    pierwsza_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="za 1/09/2026", data_waluty="2026-09-10")
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (oplacona_id, pierwsza_id))
    conn.commit()
    druga_id = _dodaj_pozycje(conn, kwota=Decimal("-500.00"), opis="za 1/09/2026", data_waluty="2026-09-12")

    kandydat = dop.dopasuj_pozycje(conn, druga_id)

    assert kandydat is not None
    assert kandydat.faktura_id == otwarta_id
    assert kandydat.pewnosc == "pewne"
    assert "podwójna zapłata" not in kandydat.powod


def test_wplata_z_numerem_oplaconej_faktury_wskazuje_czekajaca_o_tej_samej_kwocie(conn):
    """Stały abonament 1230,00 zł: FV/2026/1 jest opłacona, FV/2026/2 czeka. Klient płaci drugą tytułem z poprzedniego
    miesiąca. Kandydatem jest FV/2026/2 („niepewne”), a powód ostrzega o numerze opłaconej faktury."""
    pierwsza_faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    druga_faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("23", "1000.00", "230.00"),))
    pierwsza_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-09-05")
    conn.execute("UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?", (pierwsza_faktura, pierwsza_id))
    conn.commit()
    druga_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-10-05")

    kandydat = dop.dopasuj_pozycje(conn, druga_id)

    assert kandydat is not None
    assert kandydat.faktura_id == druga_faktura
    assert kandydat.pewnosc == "niepewne"
    assert "FV/2026/1" in kandydat.powod and "możliwa podwójna zapłata" in kandydat.powod


# --- dopasuj_wszystkie (zbiorczo, z zapisem) ---


def test_dopasuj_wszystkie_zapisuje_tylko_pewne(conn):
    faktura_pewna = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("23", "500.00", "115.00"),))

    pewna_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    niepewna_id = _dodaj_pozycje(conn, kwota=Decimal("615.00"), opis="wplata bez tytulu", data_waluty="2026-09-06")

    raport = dop.dopasuj_wszystkie(conn)

    assert pewna_id in raport.dopasowane_automatycznie
    assert niepewna_id not in raport.dopasowane_automatycznie
    assert any(w.pozycja_id == niepewna_id for w in raport.do_przejrzenia)

    conn.row_factory = sqlite3.Row
    wiersz_pewny = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pewna_id,)).fetchone()
    assert wiersz_pewny["faktura_sprzedazy_id"] == faktura_pewna
    assert wiersz_pewny["pewnosc_dopasowania"] == "pewne"

    wiersz_niepewny = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (niepewna_id,)).fetchone()
    assert wiersz_niepewny["faktura_sprzedazy_id"] is None
    assert wiersz_niepewny["pewnosc_dopasowania"] == "niepewne"


def test_dopasuj_wszystkie_pomija_juz_dopasowane_pozycje(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    raport1 = dop.dopasuj_wszystkie(conn)
    assert pozycja_id in raport1.dopasowane_automatycznie

    raport2 = dop.dopasuj_wszystkie(conn)
    assert raport2.dopasowane_automatycznie == ()
    assert raport2.do_przejrzenia == ()


def test_dopasuj_wszystkie_zapisuje_do_dziennika_zdarzen(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    dop.dopasuj_wszystkie(conn)

    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dopasowanie_platnosci'"
    ).fetchall()
    assert len(wpisy) == 1


def test_dopasuj_nieznana_pozycje_rzuca_blad(conn):
    with pytest.raises(BankError) as exc:
        dop.dopasuj_pozycje(conn, 999999)
    assert exc.value.kod == "bank.nieznana_pozycja_wyciagu"


# --- pozycje_nierozliczone (odczyt, bez zapisu) ---


def test_pozycje_nierozliczone_nie_mutuje_bazy(conn):
    """Regresja na defekt znaleziony przy projektowaniu ekranów: jedyną
    funkcją liczącą nierozliczone pozycje była `dopasuj_wszystkie`, a ta
    MUTUJE (zapisuje 'pewne' dopasowania i wpis do dziennika zdarzeń) —
    ekran, który ma tylko POKAZAĆ liczbę nierozliczonych pozycji, nie może
    jej wołać, bo samo otwarcie ekranu zmieniałoby księgi.

    Scenariusz jest skonstruowany tak, żeby `dopasuj_wszystkie` na TYCH
    SAMYCH danych faktycznie ZAPISAŁA dopasowanie (podwójne potwierdzenie:
    numer w opisie + zgodna kwota — próg 'pewne'). Test sprawdza, że
    `pozycje_nierozliczone` na identycznych danych NIE zmienia bazy w
    żaden sposób (`conn.total_changes` — licznik wszystkich wierszy
    zmienionych/wstawionych/usuniętych na tym połączeniu), nie tylko że
    zwraca "dobrą" liczbę — sam wynik przepuściłby dokładnie ten defekt."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    zmiany_przed = conn.total_changes
    wynik = dop.pozycje_nierozliczone(conn, okres="2026-09")
    assert conn.total_changes == zmiany_przed, "pozycje_nierozliczone() nie może zapisywać niczego do bazy"

    assert [w.pozycja_id for w in wynik] == [pozycja_id]

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["pewnosc_dopasowania"] is None

    wpisy_dziennika = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dopasowanie_platnosci'"
    ).fetchall()
    assert wpisy_dziennika == []

    # Dowód, że scenariusz naprawdę testuje mutację, a nie przypadek "nie
    # było czego dopasować": ta sama pozycja, na dokładnie tych samych
    # danych, faktycznie ZOSTAŁABY zapisana przez `dopasuj_wszystkie`.
    raport = dop.dopasuj_wszystkie(conn)
    assert pozycja_id in raport.dopasowane_automatycznie


def test_pozycje_nierozliczone_obie_strony_i_pomija_dopasowane(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    juz_dopasowana_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)  # zapisuje faktura_sprzedazy_id na juz_dopasowana_id

    wplata_id = _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="wplata bez tytulu", data_waluty="2026-09-06")
    wyplata_id = _dodaj_pozycje(conn, kwota=Decimal("-300.00"), opis="platnosc za material", data_waluty="2026-09-07")
    inny_miesiac_id = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="spoza okresu", data_waluty="2026-10-01")

    wynik = dop.pozycje_nierozliczone(conn, okres="2026-09")

    ids = {w.pozycja_id for w in wynik}
    assert ids == {wplata_id, wyplata_id}
    assert juz_dopasowana_id not in ids
    assert inny_miesiac_id not in ids

    kwoty = {w.pozycja_id: w.kwota for w in wynik}
    assert kwoty[wplata_id] == Decimal("500.00")
    assert kwoty[wyplata_id] == Decimal("-300.00")

    # Bez filtra okresu widać też pozycję z października.
    wynik_bez_okresu = dop.pozycje_nierozliczone(conn)
    assert inny_miesiac_id in {w.pozycja_id for w in wynik_bez_okresu}


# --- zatwierdz_dopasowanie / oznacz_bez_dopasowania ---
#
# Dowód jest od strony ODBIORCY (`pozycje_nierozliczone`), nie samej
# funkcji rozstrzygającej — reguła obowiązująca w zespole od.


def test_zatwierdz_dopasowanie_usuwa_pozycje_z_listy_do_przejrzenia(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")

    assert pozycja_id in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert pozycja_id not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_sprzedazy_id"] == faktura_id
    assert wiersz["pewnosc_dopasowania"] == "pewne"


def test_zatwierdz_dopasowanie_zakup(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew wychodzacy")

    assert pozycja_id in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert pozycja_id not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_zakupu_id"] == faktura_id
    assert wiersz["pewnosc_dopasowania"] == "pewne"


def test_oznacz_bez_dopasowania_usuwa_pozycje_z_listy_do_przejrzenia(conn):
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("77.00"), opis="cos niezrozumialego")

    assert pozycja_id in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    dop.oznacz_bez_dopasowania(conn, pozycja_id)

    assert pozycja_id not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["faktura_zakupu_id"] is None


def test_oznacz_bez_dopasowania_przetrwa_ponowne_dopasuj_wszystkie(conn):
    """Wymóg: automat, który przy kolejnym `dopasuj_wszystkie`
    nadpisuje ręczną 
    jej nie zna — pozycja raz rozstrzygnięta jako "brak dopasowania" ma
    NIGDY nie wrócić do listy do przejrzenia, nawet po wielu kolejnych
    uruchomieniach automatu."""
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("77.00"), opis="cos niezrozumialego")
    dop.oznacz_bez_dopasowania(conn, pozycja_id)

    raport = dop.dopasuj_wszystkie(conn)

    assert pozycja_id not in raport.dopasowane_automatycznie
    assert pozycja_id not in {w.pozycja_id for w in raport.do_przejrzenia}
    assert pozycja_id not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}


def test_zatwierdz_dopasowanie_zapisuje_do_dziennika_zdarzen(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dopasowanie_platnosci_reczne'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0]["encja"] == "wyciag_pozycja"
    assert wpisy[0]["encja_id"] == pozycja_id


def test_oznacz_bez_dopasowania_zapisuje_do_dziennika_zdarzen(conn):
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("77.00"), opis="cos niezrozumialego")

    dop.oznacz_bez_dopasowania(conn, pozycja_id)

    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dopasowanie_platnosci_brak'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0]["encja"] == "wyciag_pozycja"
    assert wpisy[0]["encja_id"] == pozycja_id


def test_zatwierdz_dopasowanie_juz_dopasowanej_pozycji_rzuca_blad(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.dopasuj_wszystkie(conn)  # zapisuje 'pewne' dopasowanie automatycznie

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
    assert exc.value.kod == "bank.pozycja_juz_rozstrzygnieta"


def test_oznacz_bez_dopasowania_juz_rozstrzygnietej_pozycji_rzuca_blad(conn):
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("77.00"), opis="cos niezrozumialego")
    dop.oznacz_bez_dopasowania(conn, pozycja_id)

    with pytest.raises(BankError):
        dop.oznacz_bez_dopasowania(conn, pozycja_id)


def test_zatwierdz_dopasowanie_nieznana_pozycje_rzuca_blad(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    with pytest.raises(BankError):
        dop.zatwierdz_dopasowanie(conn, 999999, faktura_id=faktura_id, typ="sprzedaz")


def test_oznacz_bez_dopasowania_nieznana_pozycje_rzuca_blad(conn):
    with pytest.raises(BankError):
        dop.oznacz_bez_dopasowania(conn, 999999)


def _kasowa_z_zaplata_reczna(conn, faktura_id: int, kwota_reczna: str) -> None:
    """Faktura na metodzie kasowej (wiersz kasowy w rejestrze) z zapłatą wpisaną ręcznie."""
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, kasowa, nabywca_czynny) "
        "VALUES ('2026-09', ?, '1111111111', 'Gmina Testowa', 'FV/2026/1', '2026-09-05', '2026-09-05', "
        "'1000.00', '230.00', 1, 1)",
        (faktura_id,),
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-09-05', ?)",
        (faktura_id, kwota_reczna),
    )
    conn.commit()


def test_automat_nie_przypisuje_wplaty_ponad_brutto_faktury_kasowej(conn):
    """Ręczna zapłata 1230,00 zł pokrywa fakturę kasową 1230,00 zł brutto. Przelew 1230,00 zł z numerem
    w opisie (zwykle 'pewne') dałby 2460,00 zł przy brutto 1230,00 zł, a `rozloz` odmawia takiego JPK za
    wszystkie okresy. Automat zostawia pozycję do przejrzenia."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _kasowa_z_zaplata_reczna(conn, faktura_id, "1230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None
    (wiersz,) = [w for w in raport.do_przejrzenia if w.pozycja_id == pozycja_id]
    # Faktura w pełni zapłacona ręcznie: reszta zero odmawia przed sprawdzeniem brutto, więc automat nie
    # dostaje też odmowy przekroczenia (kolejność z 55dda061b).
    assert "faktura nie ma już czego zapłacić" in wiersz.kandydat.powod


def test_zatwierdz_odmawia_wplaty_rownej_recznej_zaplacie_kasowej_z_numerem_faktury(conn):
    """Ręczna zapłata 1230,00 zł z 5 września i pozycja wyciągu 1230,00 zł z tego samego dnia to jedna wpłata
    policzona dwa razy (7e0fe785d). Duplikat idzie przed resztą i przed brutto, więc zatwierdzenie odmawia kodem
    duplikatu i nie zapisuje przypisania."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _kasowa_z_zaplata_reczna(conn, faktura_id, "1230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.kasowa_reczna_ta_sama_wplata"
    assert "tą samą wpłatą" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None


def test_zatwierdz_odmawia_wplaty_ponad_brutto_faktury_kasowej_z_numerem_faktury(conn):
    """Ręczna zapłata 500,00 zł, potem przelew 1230,00 zł z innego dnia. Reszta 730,00 zł wymaga zgody na nadpłatę,
    którą dajemy, więc odmawia dopiero przekroczenie brutto (zapłacone 500 zł + 1230 zł > brutto 1230 zł)."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _kasowa_z_zaplata_reczna(conn, faktura_id, "500.00")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu", data_waluty="2026-09-06"
    )

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", zgoda_na_nadplate=True
        )

    assert blad.value.kod == "bank.kasowa_przekroczenie_brutto"
    assert str(blad.value).startswith("Faktura FV/2026/1: brutto 1230.00 zł, zapłacone już 500.00 zł.")
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None


def test_zatwierdz_dopasowanie_zly_typ_rzuca_blad(conn):
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")
    with pytest.raises(ValueError):
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=1, typ="cokolwiek")

def test_pewne_zakup_gdy_numer_ksef_w_opisie(conn):
    """Numer KSeF faktury w opisie płatności to potwierdzenie treści na
    poziomie samej faktury: od 1.01.2027 właśnie on musi być w tytule
    przelewu za fakturę ustrukturyzowaną (art. 108g ustawy o VAT), więc
    nie ma sensowniejszego tekstu do zaklaimowania płatności."""
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-09-01")
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-1230.00"),
        opis="Zaplata za 9999999999-20260905-ABCDEF123456-A1",
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert "numer KSeF faktury w opisie" in kandydat.powod


def test_zakup_od_2027_bez_numeru_ksef_w_tytule_dostaje_uwage_z_tytulem(conn):
    """Kontrola z art. 108g ustawy o VAT: płatność od 1.01.2027 za fakturę
    z numerem KSeF, której opis numeru nie niesie, dostaje dopisek
    z przepisem i GOTOWYM tytułem do wpisania w banku."""
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-1230.00"),
        opis="Przelew za F/1",
        data_waluty="2027-01-15",
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 108g" in kandydat.powod
    assert "Za fakturę F/1; nr KSeF 9999999999-20260905-ABCDEF123456-A1" in kandydat.powod


def test_zakup_do_2026_bez_numeru_ksef_w_tytule_bez_uwagi(conn):
    """Do 31.12.2026 numer KSeF w tytule nie jest jeszcze obowiązkiem
    (art. 108g stosuje się do płatności od 1.01.2027), więc kontrola
    milczy — dopisek na płatnościach z 2026 r. wypomniałby właścicielowi
    coś, czego wtedy nie mógł zrobić."""
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-1230.00"),
        opis="Przelew za F/1",
        data_waluty="2026-12-31",
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert "art. 108g" not in kandydat.powod


def test_tytul_przelewu_za_fakture_zakupu_odmawia_bez_numeru_ksef():
    """Faktura spoza KSeF (np. import usług) nie ma numeru, więc tytuł
    z numerem KSeF nie da się złożyć: odmowa, nie tytuł bez numeru."""
    with pytest.raises(ValueError, match="nie ma numeru KSeF"):
        dop.tytul_przelewu_za_fakture_zakupu("", "F/1")


def test_zatwierdz_dopasowanie_odmawia_zlego_kierunku_stanu_i_braku_faktury(conn):
    wystawiona = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    robocza = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", status="robocza", pozycje=(("23", "1000.00", "230.00"),))
    wyplata = _dodaj_pozycje(conn, kwota=Decimal("-500.00"), opis="wypłata")
    wplyw = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wpłata")
    for pozycja_id, faktura_id, kod in (
        (wyplata, wystawiona, "bank.kierunek_platnosci"),
        (wplyw, robocza, "bank.faktura_niewystawiona"),
        (wplyw, 999, "bank.nieznana_faktura"),
    ):
        with pytest.raises(BankError) as blad:
            dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
        assert blad.value.kod == kod
    assert {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)} == {wyplata, wplyw}


def test_znacznik_podpola_mt940_nie_zamyka_numeru_faktury_w_tytule(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "81.30", "18.70"),))
    fv_12 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/12", pozycje=(("23", "81.30", "18.70"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="~20Zaplata za FV/2026/1~212")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.faktura_id == fv_12
    assert kandydat.pewnosc == "pewne"


def test_znacznik_podpola_mt940_przed_numerem_nie_blokuje_granicy(conn):
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/12", pozycje=(("23", "81.30", "18.70"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("100.00"), opis="~20FV/2026/12")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.faktura_id == fv


def test_ksef_przeciety_znacznikiem_podpola_zakup_nie_dostaje_uwagi_108g(conn):
    _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20270105-ABCDEF123456-A1", netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-1230.00"),
        opis="Zaplata 9999999999-20~21270105-ABCDEF123456-A1",
        data_waluty="2027-01-15",
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.pewnosc == "pewne"
    assert "art. 108g" not in kandydat.powod


def test_zakupy_bez_numeru_w_opisie_nie_sprawdzaja_numeru_kazdej_faktury(conn, monkeypatch):
    # Sto opłaconych faktur (każda ma już przypisaną płatność z wyciągu) z numerami nieobecnymi w opisie nowej płatności.
    for i in range(100):
        faktura_id = _dodaj_fakture_zakupu(
            conn, nr_ksef=f"9999999999-20260905-ABCDEF{i:06d}-A1", netto="1000.00", vat="230.00"
        )
        conn.execute("UPDATE faktura_zakupu SET numer_faktury = ? WHERE id = ?", (f"FZ/{i}", faktura_id))
        oplata_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis=f"PRZELEW {i}")
        conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = ? WHERE id = ?", (faktura_id, oplata_id))
    conn.commit()
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="PRZELEW BEZ NUMERU")
    wywolania: list[str] = []
    oryginal = dop._caly_numer

    def _policz(numer: str, opis: str) -> bool:
        # Liczymy tylko numery faktur (`fz/…`), bo NIP dostawcy sprawdza osobna ścieżka i jest wspólny dla wszystkich.
        if numer.startswith("fz/"):
            wywolania.append(numer)
        return oryginal(numer, opis)

    monkeypatch.setattr(dop, "_caly_numer", _policz)

    dop.dopasuj_pozycje(conn, pozycja_id)

    assert wywolania == []


def test_zapytanie_po_kwocie_korzysta_z_indeksu_brutto(conn):
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="PRZELEW BEZ NUMERU")
    zapytania: list[str] = []

    conn.set_trace_callback(zapytania.append)
    try:
        dop.dopasuj_pozycje(conn, pozycja_id)
    finally:
        conn.set_trace_callback(None)

    po_kwocie = [z for z in zapytania if "CAST(brutto AS REAL)" in z]
    assert po_kwocie, "zapytanie po kwocie nie poszło do bazy"
    plan = " ".join(str(w[3]) for w in conn.execute("EXPLAIN QUERY PLAN " + po_kwocie[0]).fetchall())
    assert "idx_faktura_zakupu_brutto" in plan


class _LiczacePolaczenie:
    """Połączenie, które liczy wiersze zwrócone do Pythona przez zapytania o `nr_ksef`."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self.wiersze = 0

    def execute(self, sql: str, parametry: tuple = ()) -> "_LiczacyKursor | sqlite3.Cursor":
        kursor = self._conn.execute(sql, parametry)
        return _LiczacyKursor(kursor, self) if "zrodlo = 'ksef' AND nr_ksef" in sql else kursor

    def __getattr__(self, nazwa: str):
        return getattr(self._conn, nazwa)


class _LiczacyKursor:
    def __init__(self, kursor: sqlite3.Cursor, licznik: _LiczacePolaczenie) -> None:
        self._kursor = kursor
        self._licznik = licznik

    def fetchall(self) -> list:
        wiersze = self._kursor.fetchall()
        self._licznik.wiersze += len(wiersze)
        return wiersze

    def fetchone(self):
        wiersz = self._kursor.fetchone()
        if wiersz is not None:
            self._licznik.wiersze += 1
        return wiersz


def test_zapytanie_ksef_pobiera_tylko_faktury_wskazane_w_przelewie(conn):
    # Sto faktur z numerami KSeF, a w przelewie dwa z nich: do Pythona wraca tylko para, nie cała lista.
    for i in range(100):
        _dodaj_fakture_zakupu(conn, nr_ksef=f"9999999999-20260905-ABCDEF{i:06d}-A1", netto="1000.00", vat="230.00")
    konto = f"9999999999-20260905-ABCDEF{3:06d}-A1"
    drugi = f"9999999999-20260905-ABCDEF{7:06d}-A1"
    conn.row_factory = sqlite3.Row  # jak w `dopasuj_pozycje`: wiersze czyta się po nazwach kolumn
    licznik = _LiczacePolaczenie(conn)

    dop._wiele_faktur_ksef_w_przelewie(licznik, Decimal("2460.00"), f"Platnosc {konto} i {drugi}", date(2027, 3, 1))

    assert licznik.wiersze == 2


def test_znacznik_podpola_miedzy_cyfra_a_litera_oddziela_numer_faktury(conn):
    # Przykład z recenzji: znacznik ~21 stoi między numerem faktury a następnym słowem, więc numer ma zostać oddzielony.
    assert "FZ/77/2026 dziekujemy" in dop._opis_do_szukania("~20Zaplata FZ/77/2026~21dziekujemy")
    # Znacznik wciśnięty w środek numeru (`1~212`) znika, a numer zostaje cały.
    assert dop._opis_do_szukania("FV/2026/1~212") == "FV/2026/12"


def test_numer_faktury_za_znacznikiem_podpola_potwierdza_kandydata(conn):
    fz = _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF000077-A1", netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = ? WHERE id = ?", ("FZ/77/2026", fz))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="~20Zaplata FZ/77/2026~21dziekujemy")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    # Pewność zależy od 108g (status kontrahenta w tym teście nie jest znany), więc sprawdzamy rozpoznanie numeru.
    assert kandydat is not None and kandydat.faktura_id == fz
    assert "numer faktury dostawcy" in kandydat.powod


def test_ksef_z_znacznikiem_podpola_w_srodku_numeru_nadal_sie_znajduje(conn):
    fz = _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF000077-A1", netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Platnosc 9999999999-20260905~21-ABCDEF000077-A1"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None and kandydat.faktura_id == fz


def test_zaplata_rr_bez_wpisu_zapisu_pokazuje_ostrzezenie_z_numerem_rr(cfg_rr, conn_rr):
    from eliczydlo.bank import model as bank_model
    from tests.test_vat_rr_uslugi import _rolnik, _wystaw

    _rachunek_wlasny(conn_rr, "PL61109010140000071219812874", "PLN")
    wynik = _wystaw(cfg_rr, conn_rr, _rolnik(conn_rr))
    fz_id, numer = conn_rr.execute(
        "SELECT faktura_zakupu_wystawienia_id, numer FROM faktura_rr WHERE id = ?", (wynik.id,)
    ).fetchone()
    brutto = conn_rr.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (fz_id,)).fetchone()[0]
    bank_model.importuj(
        conn_rr,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty="2027-04-20",
                kwota=-Decimal(brutto),
                opis="Zaplata RR",
                zrodlo_pliku="wyciag.csv",
                typ_zrodla="csv",
            )
        ],
    )
    pozycja_id = conn_rr.execute("SELECT id FROM wyciag_pozycja").fetchone()[0]

    ostrzezenia = dop.zatwierdz_dopasowanie(
        conn_rr, pozycja_id, faktura_id=fz_id, typ="zakup", zaplata_mpp=None, roznica_w_kpir=False
    )

    assert any("rr zaplac" in zdanie and numer in zdanie for zdanie in ostrzezenia)


def test_numer_faktury_dostawcy_stoi_w_opisie_jako_calosc():
    assert dop._caly_numer("1/12/2026", "zapłata FV 1/12/2026, dziękuję")
    assert dop._caly_numer("1/12/2026", "FV1/12/2026")
    for opis in ("FV 11/12/2026", "FV 1/12/20261", "FV 1/12/2026/A", "FV 5/1/12/2026"):
        assert not dop._caly_numer("1/12/2026", opis), opis


def test_dwie_takie_same_operacje_bez_salda_wchodza_obie_a_ponowny_import_nic_nie_dopisuje(conn):
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny="PL0", data_waluty="2026-09-05", kwota=Decimal("-15.00"), opis="opłata",
        zrodlo_pliku="wyciag.csv", typ_zrodla="csv",
    )
    assert len(bank_model.importuj(conn, [pozycja, pozycja]).zaimportowane) == 2
    ponowny = bank_model.importuj(conn, [pozycja, pozycja])
    assert (ponowny.zaimportowane, ponowny.pominiete_duplikaty) == ((), 2)


def test_reczna_zaplata_odmawia_gdy_wplata_z_wyciagu_juz_jest_przypisana_do_tej_faktury(conn, cfg):
    """Pozycja wyciągu 500,00 zł z 5.09.2026 jest już przypisana do faktury kasowej 1230,00 zł brutto. Ta sama kwota i dzień
    zapisana ręcznie jako zapłata policzyłaby ją drugi raz. Przed poprawką odmowa patrzyła tylko na niedopasowane pozycje
    i ręczna zapłata przechodziła. Ręcznie: 500 zł z wyciągu + 500 zł ręcznie = 1000 zł, czyli poniżej brutto 1230 zł, więc odmowa
    idzie przez duplikat, a nie przez przekroczenie."""
    oznacz_podmiot(conn)
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, kasowa, nabywca_czynny) "
        "VALUES ('2026-09', ?, '1111111111', 'Gmina Testowa', 'FV/2026/1', '2026-09-05', '2026-09-05', "
        "'1000.00', '230.00', 1, 1)",
        (faktura_id,),
    )
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="przelew za FV/2026/1")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy_uslugi.zaplac_fakture(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id,
            data_zaplaty=date(2026, 9, 5), kwota="500,00",
        )

    assert blad.value.kod == "podatki.vat_kasowy_wplata_na_wyciagu"
    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata").fetchone()[0] == 0


def _faktura_kasowa_1230(conn, numer: str) -> int:
    """Faktura kasowa 1230,00 zł brutto (1000,00 + 230,00) z wierszem rejestru sprzedaży, nabywca czynny."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer=numer, pozycje=(("23", "1000.00", "230.00"),))
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, kasowa, nabywca_czynny) "
        "VALUES ('2026-09', ?, '1111111111', 'Gmina Testowa', ?, '2026-09-05', '2026-09-05', "
        "'1000.00', '230.00', 1, 1)",
        (faktura_id, numer),
    )
    conn.commit()
    return faktura_id


def test_reczna_zaplata_odmawia_gdy_przydzial_z_rozdzielonego_przelewu_jest_ta_sama_wplata(conn, cfg):
    """Przelew 1500,00 zł z 5.09.2026 rozdzielony na 500,00 zł (faktura A) i 1000,00 zł (faktura B). Ręczna zapłata
    500,00 zł za fakturę A tego dnia to ta sama wpłata co przydział, więc odmowa. Porównanie idzie kwotą przydziału:
    przelew 1500,00 zł nie zgadza się z 500,00 zł, a odmowa przed poprawką nie padała."""
    oznacz_podmiot(conn)
    faktura_a = _faktura_kasowa_1230(conn, "FV/2026/1")
    faktura_b = _faktura_kasowa_1230(conn, "FV/2026/2")
    wplata_id = _dodaj_pozycje(conn, kwota=Decimal("1500.00"), opis="przelew za FV/2026/1 i FV/2026/2")
    dop.rozdziel_wplate(conn, wplata_id, przydzialy=[(faktura_a, Decimal("500.00")), (faktura_b, Decimal("1000.00"))])

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy_uslugi.zaplac_fakture(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_a,
            data_zaplaty=date(2026, 9, 5), kwota="500,00",
        )

    assert blad.value.kod == "podatki.vat_kasowy_wplata_na_wyciagu"
    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata").fetchone()[0] == 0


def test_reczna_zaplata_innej_kwoty_niz_przydzial_z_rozdzielonego_przelewu_przechodzi(conn, cfg):
    """Ten sam rozdział co wyżej. Ręczna zapłata 700,00 zł za fakturę A tego dnia to inna wpłata niż przydział 500,00 zł,
    więc przechodzi. Razem z przydziałem to 1200 zł, czyli w granicach brutto 1230 zł (niżej nie ma nadpłaty).
    Ta asercja pilnuje, że porównanie nie odmawia każdej zapłaty za fakturę rozdzieloną."""
    oznacz_podmiot(conn)
    faktura_a = _faktura_kasowa_1230(conn, "FV/2026/1")
    faktura_b = _faktura_kasowa_1230(conn, "FV/2026/2")
    wplata_id = _dodaj_pozycje(conn, kwota=Decimal("1500.00"), opis="przelew za FV/2026/1 i FV/2026/2")
    dop.rozdziel_wplate(conn, wplata_id, przydzialy=[(faktura_a, Decimal("500.00")), (faktura_b, Decimal("1000.00"))])

    vat_kasowy_uslugi.zaplac_fakture(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_a,
        data_zaplaty=date(2026, 9, 5), kwota="700,00",
    )

    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?", (faktura_a,)).fetchone()[0] == 1


def test_zatwierdz_odmawia_wplaty_z_wyciagu_ktora_jest_juz_reczna_zaplata_tego_dnia(conn):
    """Faktura kasowa 12 300,00 zł brutto. Ręczna zapłata 4 000,00 zł z 5.09.2026 i ten sam przelew 4 000,00 zł z
    wyciągu tego dnia: bez odmowy JPK liczyłby 8 000,00 zł zamiast 4 000,00 zł (przekroczenie brutto nie zadziała)."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/3", pozycje=(("23", "10000.00", "2300.00"),))
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, kasowa, nabywca_czynny) "
        "VALUES ('2026-09', ?, '1111111111', 'Gmina Testowa', 'FV/2026/3', '2026-09-05', '2026-09-05', "
        "'10000.00', '2300.00', 1, 1)",
        (faktura_id,),
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-09-05', '4000.00')",
        (faktura_id,),
    )
    conn.commit()
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("4000.00"), opis="przelew bez tytułu")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.kasowa_reczna_ta_sama_wplata"
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None


# --- ręczne zatwierdzenie: waluta rachunku i druga zapłata za fakturę w złotych ---


def test_dwie_faktury_zakupu_ta_sama_kwota_z_nip_w_opisie_sa_niepewne_bez_zapisu(conn):
    # Dwie faktury zakupu po 1000,00 + 230,00 = 1230,00 zł od tego samego dostawcy (NIP 1112223344, inne numery KSeF).
    # Opis potwierdza NIP obu, więc program nie wie, która faktura jest zapłacona: kandydat niepewny, bez zapisu.
    _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF123456-A1", netto="1000.00", vat="230.00")
    _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF654321-A1", netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Platnosc dla dostawcy NIP 1112223344")

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    # Sam NIP bez numeru faktury i KSeF w opisie to gałąź bez potwierdzenia tekstowego (7eccae182).
    assert "2 faktur zakupu pasuje kwotą 1230.00 — brak jednoznacznego potwierdzenia tekstowego" in kandydat.powod
    assert "sam NIP nie wystarcza" in kandydat.powod
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_zakupu_id"] is None


def test_zakup_w_euro_nie_jest_kandydatem_dla_wyplaty_z_rachunku_pln(conn):
    # Faktura 1000,00 + 230,00 = 1230,00 EUR i wypływ 1230,00 zł z rachunku w złotych: ta sama liczba, inna waluta.
    # Bez faktury w złotych program nie ma kandydata. Po przestawieniu faktury na PLN ta sama pozycja dostaje kandydata,
    # więc brak kandydata wynika z waluty, a nie z innego błędu.
    faktura_id = _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF123456-A1", netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew wychodzacy")
    assert dop.dopasuj_pozycje(conn, pozycja_id) is None

    conn.execute("UPDATE faktura_zakupu SET waluta = 'PLN' WHERE id = ?", (faktura_id,))
    conn.commit()
    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None
    assert kandydat.faktura_id == faktura_id
    assert kandydat.pewnosc == "niepewne"


def test_zatwierdz_zakup_w_zlotych_z_rachunku_eur_odmowa_bez_zapisu(conn):
    # Faktura zakupu 1000,00 + 230,00 = 1230,00 zł i wypłata 1230,00 z rachunku w euro. Kwoty zgadzają się
    # co do liczby, ale waluta nie, a automat takiej pary nie łączy. Ręcznie też nie wolno.
    _rachunek_wlasny(conn, "DE89370400440532013000", "EUR")
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pozycja_id = _dodaj_pozycje(
        conn,
        rachunek_wlasny="DE89370400440532013000",
        kwota=Decimal("-1230.00"),
        opis="przelew wychodzacy",
    )

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="zakup")

    assert exc.value.kod == "bank.waluta_nie_zgadza"
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    assert wiersz["faktura_zakupu_id"] is None


def test_druga_zaplata_w_zlotych_za_ta_sama_fakture_odmowa_bez_zapisu(conn):
    # Faktura zakupu 1230,00 zł (1000,00 + 230,00). Pierwszy przelew zostaje przypisany, drugi ta sama kwota
    # za tę samą fakturę jest odmową: reszty już nie ma, więc nie ma czego zapłacić.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew nr 1")
    druga = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="przelew nr 2", data_waluty="2026-09-06")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup")

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="zakup")

    assert exc.value.kod == "bank.faktura_juz_oplacona"
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (druga,)).fetchone()
    assert wiersz["faktura_zakupu_id"] is None


def test_wplata_czesciowa_za_fakture_w_zlotych_zostawia_reszte(conn):
    # Faktura zakupu 1230,00 zł. Wpłata 300,00 zł, potem reszta 930,00 zł ( ręcznie: 1230 - 300 = 930). Obie przypisują się.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("-300.00"), opis="zaliczka")
    reszta = _dodaj_pozycje(conn, kwota=Decimal("-930.00"), opis="reszta", data_waluty="2026-09-06")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup")
    dop.zatwierdz_dopasowanie(conn, reszta, faktura_id=faktura_id, typ="zakup")
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id IN (?, ?) ORDER BY id", (pierwsza, reszta)
    ).fetchall()
    assert [w["faktura_zakupu_id"] for w in wiersze] == [faktura_id, faktura_id]


def test_nadplata_za_fakture_w_zlotych_odmowa_bez_zapisu(conn):
    # Po zaliczce 1000,00 zł reszta to 230,00 zł. Płatność 231,00 zł by ją przekroczyła: odmowa bez zapisu.
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("-1000.00"), opis="zaliczka")
    nadplata = _dodaj_pozycje(conn, kwota=Decimal("-231.00"), opis="za dużo", data_waluty="2026-09-06")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="zakup")

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, nadplata, faktura_id=faktura_id, typ="zakup")

    assert exc.value.kod == "bank.nadplata_faktury"
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (nadplata,)).fetchone()
    assert wiersz["faktura_zakupu_id"] is None


def test_data_w_tytule_nie_czyta_sie_jako_numer_faktury(conn):
    """Stały abonament z tytułem „Zaplata za FV 2026-11-30” wpłaca 1230,00 zł (1000,00 + 230,00 VAT).
    „2026-11-30” to data, nie numer FV/2026/11. Bez prawej granicy numer FV/2026/11 stoi w opisie,
    więc wpłata przechodzi automatycznie jako „pewne”. Po poprawce numeru w opisie nie ma, a jedyna faktura
    z tą kwotą idzie do przejrzenia jako „niepewne”."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/11", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV 2026-11-30")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert [w.kandydat.pewnosc for w in raport.do_przejrzenia] == ["niepewne"]


def test_abonament_sam_nip_nie_daje_pewnego_drugiej_platnosci(conn):
    """Abonament: FV 1 i FV 2 od jednego dostawcy, po 1230,00 zł (1000,00 + 230,00). FV 1 jest już
    dopasowana. Drugi przelew 1230,00 zł z tytułem „FV 1 NIP 1112223344” (FV 1 zapłacona dwa razy) nie może
    przypisać się do FV 2 jako „pewne”: tytuł wskazuje FV 1, a NIP jest wspólny dla obu faktur.
    Przed poprawką automat przypisywał przelew do FV 2 (dopasowane_automatycznie == (druga,))."""
    fv1 = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    fv2 = _dodaj_fakture_zakupu(conn, nr_ksef="9999999999-20260905-ABCDEF123456-B2", netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'F/2' WHERE id = ?", (fv2,))
    conn.commit()
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="FV 1 NIP 1112223344")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=fv1, typ="zakup")
    druga = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="FV 1 NIP 1112223344", data_waluty="2026-09-20")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert [(w.pozycja_id, w.kandydat.faktura_id, w.kandydat.pewnosc) for w in raport.do_przejrzenia] == [
        (druga, fv2, "niepewne")
    ]


def test_zakup_oplacony_gotowka_nie_jest_kandydatem_na_przelew_z_nip(conn):
    """Faktura 1000,00 + 230,00 = 1230,00 zł opłacona kartą i zapisana jako zapłata bez rachunku. Przelew 1230,00 zł
    z NIP dostawcy w tytule nie może jej zaklaimować: faktura ma już zapłatę. Przed poprawką kandydatem była ta
    faktura jako „pewne” po samym NIP."""
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2026-09-06', '1230.00')",
        (faktura,),
    )
    conn.commit()
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Platnosc dla dostawcy NIP 1112223344", data_waluty="2026-09-20"
    )

    assert dop.dopasuj_pozycje(conn, pozycja_id) is None


def test_zaplata_sprzed_wystawienia_faktury_nie_jest_pewna_nawet_z_numerem(conn):
    """C001#8: faktura zakupu 1000,00 zł netto + 230,00 zł VAT = 1230,00 zł brutto, z numerem FAKT/9/2026 w
    fakturze, wystawiona 2026-02-20. Przelew 1230,00 zł z 2026-02-10 z tym numerem w tytule jest sprzed wystawienia
    i nie może być zapłatą tej faktury bez potwierdzenia. Przed poprawką było „pewne”, po poprawce „niepewne”
    z dopiskiem o dacie."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-02-20")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FAKT/9/2026' WHERE id = ?", (faktura_id,))
    conn.commit()
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Platnosc za FAKT/9/2026", data_waluty="2026-02-10"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "sprzed wystawienia faktury (2026-02-20)" in kandydat.powod


def test_zaplata_sprzed_wystawienia_faktury_dopisuje_date_przy_samym_nip(conn):
    """Ta sama faktura 1230,00 zł z 2026-02-20, przelew z 2026-02-10 tylko z NIP dostawcy. Kandydat zostaje do
    przejrzenia z dopiskiem, że płatność jest sprzed wystawienia; bez dopisku trudno było to odróżnić."""
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-02-20")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Platnosc dla dostawcy NIP 1112223344", data_waluty="2026-02-10"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "sprzed wystawienia faktury (2026-02-20)" in kandydat.powod


def test_zaplata_po_wystawieniu_faktury_nadal_jest_kandydatem_niepewnym(conn):
    """Kontrola granicy dla poprawki sprzed wystawienia: ta sama faktura 1230,00 zł z 2026-02-20 i przelew
    z 2026-02-25 z NIP w tytule to nadal kandydat, ale „niepewne” (sam NIP nie wystarcza do pewnego dopasowania)."""
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-02-20")
    pozycja_id = _dodaj_pozycje(
        conn, kwota=Decimal("-1230.00"), opis="Platnosc dla dostawcy NIP 1112223344", data_waluty="2026-02-25"
    )

    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)

    assert kandydat is not None
    assert kandydat.faktura_id == faktura
    assert kandydat.pewnosc == "niepewne"


def test_cofnij_brak_dopasowania_wraca_pozycja_do_przejrzenia(conn):
    """C015#6: wpłata 1230,00 zł płacąca FV/2026/1 (1000,00 zł netto + 230,00 zł VAT) omyłkowo rozstrzygnięta jako
    „brak dopasowania”: znika z listy nierozliczonych. Po cofnięciu wraca, znika wiersz rozstrzygnięcia, jest wpis
    w dzienniku i automat dopasowuje ją do faktury jako „pewne”. Przed poprawką nie było czego wołać (AttributeError)."""
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.oznacz_bez_dopasowania(conn, pozycja_id)
    assert pozycja_id not in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}

    dop.cofnij_brak_dopasowania(conn, pozycja_id)

    assert pozycja_id in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}
    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0] == 0
    wpisy = conn.execute(
        "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'dopasowanie_platnosci_brak_cofniete' AND encja_id = ?",
        (pozycja_id,),
    ).fetchall()
    assert len(wpisy) == 1
    kandydat = dop.dopasuj_pozycje(conn, pozycja_id)
    assert kandydat is not None and kandydat.pewnosc == "pewne"


def test_cofnij_brak_dopasowania_odmawia_bez_rozstrzygniecia(conn):
    """Bez wpisu „brak dopasowania” nie ma czego cofać (`bank.brak_dopasowania_nie_ma`); nieznana pozycja to
    `bank.nieznana_pozycja_wyciagu`. Obie odmowy bez zmiany danych."""
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("77.00"), opis="cos niezrozumialego")

    with pytest.raises(BankError) as bez_wpisu:
        dop.cofnij_brak_dopasowania(conn, pozycja_id)
    assert bez_wpisu.value.kod == "bank.brak_dopasowania_nie_ma"

    with pytest.raises(BankError) as nieznana:
        dop.cofnij_brak_dopasowania(conn, 999999)
    assert nieznana.value.kod == "bank.nieznana_pozycja_wyciagu"
    assert pozycja_id in {w.pozycja_id for w in dop.pozycje_nierozliczone(conn)}


def test_numer_faktury_przed_kwota_po_spacji_jest_rozpoznany():
    """Numer, po którym stoi spacja i kwota, to numer faktury: "FV/2026/12 7000,00" daje FV/2026/12.
    Krótszy numer nie pasuje do dłuższego: FV/2026/1 nie wychodzi z FV/2026/12 (cyfra po numerze).
    Data "FV 2026-11-30" dalej nie daje numeru FV/2026/11, bo po nim stoi separator i cyfra."""
    assert dop._numery_faktur_sprzedazy_w_opisie("Zaplata FV/2026/12 7000,00") == ["FV/2026/12"]
    assert "FV/2026/1" not in dop._numery_faktur_sprzedazy_w_opisie("Zaplata FV/2026/12 7000,00")
    assert dop._numery_faktur_sprzedazy_w_opisie("Faktura z FV 2026-11-30") == []


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _wplata_rozdzielona_na_dwie_faktury(conn) -> tuple[int, int]:
    """Wpłata 1330,00 zł rozdzielona na FV/2026/1 (1230,00 zł) i FV/2026/2 (100,00 zł). Trzecia faktura FV/2026/3 ma
    brutto 1330,00 zł: bez odmowy wpłata przypisałaby się do niej drugi raz, a pieniądze pokryłyby trzy faktury."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    fv2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("23", "81.30", "18.70"),))
    fv3 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/3", pozycje=(("23", "1081.30", "248.70"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1330.00"), opis="przelew za trzy faktury")
    dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1230.00")), (fv2, Decimal("100.00"))])
    return wplata, fv3


def _liczba_przydzialow(conn, pozycja_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0]


def test_zatwierdzenie_odmawia_wplaty_juz_rozdzielonej(conn):
    wplata, fv3 = _wplata_rozdzielona_na_dwie_faktury(conn)

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=fv3, typ="sprzedaz")

    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert "cofnij-przypisanie" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] is None
    assert _liczba_przydzialow(conn, wplata) == 2


def test_brak_dopasowania_odmawia_wplaty_juz_rozdzielonej(conn):
    wplata, _ = _wplata_rozdzielona_na_dwie_faktury(conn)

    with pytest.raises(BankError) as blad:
        dop.oznacz_bez_dopasowania(conn, wplata)

    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania").fetchone()[0] == 0
    assert _liczba_przydzialow(conn, wplata) == 2


def test_ponowny_rozdzial_odmawia_bez_zmiany_przydzialow(conn):
    wplata, fv3 = _wplata_rozdzielona_na_dwie_faktury(conn)

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv3, Decimal("1330.00"))])

    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert _liczba_przydzialow(conn, wplata) == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie WHERE faktura_sprzedazy_id = ?", (fv3,)
    ).fetchone()[0] == 0


def test_odrzucenie_propozycji_odmawia_wplaty_juz_rozdzielonej(conn, cfg):
    oznacz_podmiot(conn)
    wplata, _ = _wplata_rozdzielona_na_dwie_faktury(conn)

    with pytest.raises(BankError) as blad:
        uslugi_bank.odrzuc_propozycje(cfg, conn, wplata, kontekst=kontekst_testowy("odrzucenie propozycji"))

    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert conn.execute("SELECT COUNT(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0


def test_rozdzial_przy_rachunku_bez_waluty_mowi_co_uzupelnic(conn):
    """Rachunek bez waluty w kartotece to nie rachunek w walucie obcej: odmowa wskazuje, co ustawić, a nie mówi o walucie obcej."""
    _rachunek_wlasny(conn, "PL99", None)
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    wplata = _dodaj_pozycje(conn, rachunek_wlasny="PL99", kwota=Decimal("1230.00"), opis="przelew")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1230.00"))])

    assert blad.value.kod == "bank.rozdzial_waluta_rachunku"
    assert "bank rachunek ustaw-walute" in str(blad.value)
    assert "walucie obcej" not in str(blad.value)


def test_rozdzial_odmawia_nadplaty_faktury_bez_wczesniejszej_wplaty(conn):
    """FV/2026/1 na 1230,00 zł bez żadnej wcześniejszej płatności. Przydział 1500,00 zł przekracza jej resztę o 270,00 zł:
    odmowa, choć faktura nie była jeszcze opłacona."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1500.00"), opis="przelew bez tytulu")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, wplata, przydzialy=[(fv1, Decimal("1500.00"))])

    assert blad.value.kod == "bank.nadplata_faktury"
    assert _liczba_przydzialow(conn, wplata) == 0


def test_zatwierdzenie_odmawia_nadplaty_po_zaplacie_recznej_vat_kasowego(conn):
    """Faktura kasowa 1230,00 zł z ręczną zapłatą 1000,00 zł. Reszta to 230,00 zł, a wpłata 300,00 zł ją przekracza."""
    fv1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _kasowa_z_zaplata_reczna(conn, fv1, "1000.00")
    wplata = _dodaj_pozycje(conn, kwota=Decimal("300.00"), opis="przelew bez tytulu")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=fv1, typ="sprzedaz")

    assert blad.value.kod == "bank.nadplata_faktury"
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] is None


def test_zatwierdzenie_zakupu_odmawia_nadplaty_po_zaplacie_bez_rachunku(conn):
    """Faktura zakupu 1230,00 zł, zapłata gotowką bez rachunku 1000,00 zł. Reszta 230,00 zł, a przelew 300,00 zł
    ją przekracza: bez odmowy zapłata byłaby policzona dwa razy."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (faktura_id, "2026-09-01", "1000.00"),
    )
    conn.commit()
    przelew = _dodaj_pozycje(conn, kwota=Decimal("-300.00"), opis="przelew bez tytulu")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, przelew, faktura_id=faktura_id, typ="zakup")

    assert blad.value.kod == "bank.nadplata_faktury"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (przelew,)).fetchone()[0] is None


def test_cofnieta_para_nie_wraca_przy_dopasuj_wszystkie(conn):
    """Przelew 1230,00 zł z numerem FV/2026/1 w opisie to para pewna dla automatu. Właściciel ja cofa: automat
    nie przypisuje jej ponownie, tylko zostawia do przejrzenia. Ręczne zatwierdzenie tej samej pary dalej działa."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1")
    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")
    dop.cofnij_przypisanie(conn, pozycja_id)

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert [w.pozycja_id for w in raport.do_przejrzenia] == [pozycja_id]
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] is None

    dop.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == (
        faktura_id
    )


def _przypisz_pozycje_bez_ksiag(conn, pozycja_id: int, faktura_id: int) -> None:
    """Przypisanie w stanie wyciągu, bez zapisu w księgach: test sprawdza tylko odmowę i cofnięcie w banku."""
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    conn.commit()


def _dodaj_roznice_kursowa(conn, pozycja_id: int, faktura_id: int) -> None:
    """Wiersz różnicy kursowej tej zapłaty w walucie obcej. Bez wpisu KPiR (kpir_wpis_id NULL), bo cofnięcie nie
    potrzebuje storna, gdy różnica wyszła zero albo nie była księgowana."""
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_sprzedazy_id, data_platnosci, kwota_waluty, "
        "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, '2026-09-05', '600.00', '2520.00', '2550.00', '4.2500', NULL)",
        (pozycja_id, faktura_id),
    )
    conn.commit()


@pytest.mark.parametrize("odwrotnie", [False, True])
def test_dwie_raty_w_zlotych_cofaja_sie_w_dowolnej_kolejnosci(conn, odwrotnie):
    """Faktura 1230,00 zł, dwie raty w złotych: 500,00 zł i 730,00 zł. Każda rata jest zwykłą
    zapłatą bez różnicy kursowej, więc cofa się ją w dowolnej kolejności. Przed poprawką cofnięcie pierwszej pozycji
    (mniejszy id) i drugiej odmawiało przy każdej innej zapłacie tej faktury."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="rata 1 za FV/2026/1")
    druga = _dodaj_pozycje(conn, kwota=Decimal("730.00"), opis="rata 2 za FV/2026/1")
    dop.zatwierdz_dopasowanie(conn, pierwsza, faktura_id=faktura_id, typ="sprzedaz")
    dop.zatwierdz_dopasowanie(conn, druga, faktura_id=faktura_id, typ="sprzedaz")

    kolejka = (druga, pierwsza) if odwrotnie else (pierwsza, druga)
    for pozycja_id in kolejka:
        dop.cofnij_przypisanie(conn, pozycja_id)

    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL"
    ).fetchone()[0] == 0


def test_zaplata_walutowa_z_roznica_odmawia_do_cofniecia_pozniejszej(conn):
    """Faktura walutowa 1230,00 EUR: pierwsza zapłata ma różnicę kursową (wiersz
    roznica_kursowa), druga, późniejsza, nie. Cofnięcie pierwszej odmawia, dopóki druga jest przypisana, bo różnica
    liczy się od wcześniejszej zapłaty. Po cofnięciu drugiej pierwsza się cofa, a wiersz różnicy znika."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("23", "1000.00", "230.00"),), waluta="EUR"
    )
    pierwsza = _dodaj_pozycje(conn, kwota=Decimal("600.00"), opis="eur rata 1", data_waluty="2026-09-05")
    druga = _dodaj_pozycje(conn, kwota=Decimal("630.00"), opis="eur rata 2", data_waluty="2026-09-10")
    _przypisz_pozycje_bez_ksiag(conn, pierwsza, faktura_id)
    _dodaj_roznice_kursowa(conn, pierwsza, faktura_id)
    _przypisz_pozycje_bez_ksiag(conn, druga, faktura_id)

    with pytest.raises(BankError) as blad:
        dop.cofnij_przypisanie(conn, pierwsza)

    assert blad.value.kod == "bank.cofniecie_inna_zaplata"
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pierwsza,)).fetchone()[0] == (
        faktura_id
    )
    assert conn.execute("SELECT COUNT(*) FROM roznica_kursowa WHERE pozycja_id = ?", (pierwsza,)).fetchone()[0] == 1

    dop.cofnij_przypisanie(conn, druga)
    dop.cofnij_przypisanie(conn, pierwsza)

    assert conn.execute("SELECT COUNT(*) FROM roznica_kursowa").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja WHERE faktura_sprzedazy_id IS NOT NULL").fetchone()[0] == 0


@pytest.mark.parametrize(("data_korekty", "przyjeta"), [("2026-09-10", True), ("2026-09-01", False)])
def test_limit_nadplaty_liczy_korekty_do_daty_waluty_pozycji(conn, data_korekty, przyjeta):
    """Faktura 1230,00 zł, wpłata 1230,00 zł z 5 września. Korekta -230,00 zł wystawiona 10 września,
    czyli po wpłacie, nie pomniejsza jeszcze należności, więc wpłata przechodzi. Korekta wystawiona 1 września, czyli przed
    wpłatą, pomniejsza należność do 1000,00 zł, więc ta sama wpłata to nadpłata i odmawia bez zapisu."""
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _dodaj_fakture_sprzedazy(
        conn, numer="FK/2026/1", pozycje=(("23", "-200.00", "-30.00"),), koryguje=fv, data=data_korekty
    )
    wplata = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="przelew za FV/2026/1", data_waluty="2026-09-05")

    if przyjeta:
        dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=fv, typ="sprzedaz")
        assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] == fv
    else:
        with pytest.raises(BankError) as blad:
            dop.zatwierdz_dopasowanie(conn, wplata, faktura_id=fv, typ="sprzedaz")
        assert blad.value.kod == "bank.nadplata_faktury"
        assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (wplata,)).fetchone()[0] is None


def test_dwie_identyczne_wplaty_w_jednym_przebiegu_przypisuja_fakture_tylko_raz(conn):
    # Dwie wpłaty 1230,00 zł z tym samym tytułem w jednym imporcie: automat wiąże fakturę z pierwszą,
    # a druga, po zapisie pierwszej w tej samej transakcji, trafia do przejrzenia jako już przypisana.
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pierwsza_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-09-01")
    druga_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zaplata za FV/2026/1", data_waluty="2026-09-02")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == (pierwsza_id,)
    zgloszone = [w for w in raport.do_przejrzenia if w.pozycja_id == druga_id]
    assert len(zgloszone) == 1
    assert zgloszone[0].kandydat is not None
    assert zgloszone[0].kandydat.pewnosc == "niepewne"
    assert "już przypisana" in zgloszone[0].kandydat.powod
    conn.row_factory = sqlite3.Row
    wiersze = {w["id"]: w for w in conn.execute("SELECT id, faktura_sprzedazy_id FROM wyciag_pozycja").fetchall()}
    assert wiersze[pierwsza_id]["faktura_sprzedazy_id"] == faktura_id
    assert wiersze[druga_id]["faktura_sprzedazy_id"] is None


def test_zatwierdz_zakup_przyjmuje_wyplate_a_odmawia_wplywu(conn):
    zakup_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    wplyw_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="Zwrot od dostawcy")
    wyplata_id = _dodaj_pozycje(conn, kwota=Decimal("-1230.00"), opis="Przelew za FAKT/1", data_waluty="2026-09-06")

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, wplyw_id, faktura_id=zakup_id, typ="zakup")
    assert exc.value.kod == "bank.kierunek_platnosci"

    dop.zatwierdz_dopasowanie(conn, wyplata_id, faktura_id=zakup_id, typ="zakup")
    conn.row_factory = sqlite3.Row
    wiersze = {
        w["id"]: w
        for w in conn.execute("SELECT id, faktura_zakupu_id FROM wyciag_pozycja").fetchall()
    }
    assert wiersze[wplyw_id]["faktura_zakupu_id"] is None
    assert wiersze[wyplata_id]["faktura_zakupu_id"] == zakup_id


def test_zatwierdz_korekta_in_minus_przyjmuje_zwrot_a_odmawia_wplywu(conn):
    # FV 738,00 zł brutto, korekta FK in minus -369,00 zł brutto: zwrot do nabywcy to wypływ.
    _, korekta_id = _faktura_i_korekta(conn, roznica=("-300.00", "-69.00"))
    zwrot_id = _dodaj_pozycje(conn, kwota=Decimal("-369.00"), opis="Zwrot za FK/2026/1")
    wplyw_id = _dodaj_pozycje(conn, kwota=Decimal("369.00"), opis="Wplata za FK/2026/1", data_waluty="2026-09-06")

    with pytest.raises(BankError) as exc:
        dop.zatwierdz_dopasowanie(conn, wplyw_id, faktura_id=korekta_id, typ="sprzedaz")
    assert exc.value.kod == "bank.kierunek_platnosci"

    dop.zatwierdz_dopasowanie(conn, zwrot_id, faktura_id=korekta_id, typ="sprzedaz")
    conn.row_factory = sqlite3.Row
    wiersze = {
        w["id"]: w
        for w in conn.execute("SELECT id, faktura_sprzedazy_id FROM wyciag_pozycja").fetchall()
    }
    assert wiersze[zwrot_id]["faktura_sprzedazy_id"] == korekta_id
    assert wiersze[wplyw_id]["faktura_sprzedazy_id"] is None


def _rr_do_zaplaty(cfg_rr, conn_rr) -> tuple[int, str, int]:
    """Faktura RR z kartoteki i pozycja wyciągu na jej brutto, bez wpisu w rejestrze zapisów."""
    from eliczydlo.bank import model as bank_model
    from tests.test_vat_rr_uslugi import _rolnik, _wystaw

    _rachunek_wlasny(conn_rr, "PL61109010140000071219812874", "PLN")
    wynik = _wystaw(cfg_rr, conn_rr, _rolnik(conn_rr))
    fz_id, numer = conn_rr.execute(
        "SELECT faktura_zakupu_wystawienia_id, numer FROM faktura_rr WHERE id = ?", (wynik.id,)
    ).fetchone()
    brutto = conn_rr.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (fz_id,)).fetchone()[0]
    bank_model.importuj(
        conn_rr,
        [
            bank_model.PozycjaWyciagu(
                rachunek_wlasny="PL61109010140000071219812874",
                data_waluty="2027-04-20",
                kwota=-Decimal(brutto),
                opis=f"Zaplata {numer}",
                zrodlo_pliku="wyciag.csv",
                typ_zrodla="csv",
            )
        ],
    )
    pozycja_id = conn_rr.execute("SELECT id FROM wyciag_pozycja").fetchone()[0]
    return fz_id, numer, pozycja_id


def test_rozdzial_zaplaty_rr_bez_wpisu_zwraca_ostrzezenie_z_numerem_rr(cfg_rr, conn_rr):
    fz_id, numer, pozycja_id = _rr_do_zaplaty(cfg_rr, conn_rr)
    brutto = conn_rr.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (fz_id,)).fetchone()[0]

    ostrzezenia = dop.rozdziel_zaplate_zakupu(conn_rr, pozycja_id, przydzialy=[(fz_id, Decimal(brutto))])

    assert any("rr zaplac" in zdanie and numer in zdanie for zdanie in ostrzezenia)


def test_automat_zaplaty_rr_bez_wpisu_zwraca_ostrzezenie_z_numerem_rr(cfg_rr, conn_rr):
    fz_id, numer, pozycja_id = _rr_do_zaplaty(cfg_rr, conn_rr)

    raport = dop.dopasuj_wszystkie(conn_rr)

    assert pozycja_id in raport.dopasowane_automatycznie
    assert any("rr zaplac" in zdanie and numer in zdanie for zdanie in raport.ostrzezenia)
