"""Różnica kursowa przy zapłacie zobowiązania w walucie obcej (art. 15a CIT) w księgach spółki.

Liczby policzone ręcznie z przepisu:
* faktura zakupu 1000,00 EUR netto i 230,00 EUR VAT, brutto 1230,00 EUR, kurs NBP z dnia
  powstania 4,3100 zł za EUR (art. 15a ust. 2 pkt 2 i ust. 6);
* zobowiązanie w złotych po kursie z dnia powstania: 1230 x 4,31 = 5301,30 zł;
* zapłata z rachunku w złotych 5350,00 zł: faktyczny kurs banku 5350,00 / 1230 = 4,35 zł,
  różnica 5350,00 - 5301,30 = 48,70 zł jest kosztem finansowym (art. 15a ust. 3 pkt 2),
  konto 755 Wn, a bank 130 Ma;
* zapłata 5250,00 zł jest mniejsza od zobowiązania 5301,30 zł: z kwoty nie da się odróżnić
  części faktury od przychodu kursowego, więc program nie zamyka faktury i zostawia ją człowiekowi.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_WYSTAWIENIE = date(2027, 3, 10)
_TERMIN = date(2027, 3, 24)
_ZAPLATA = date(2027, 3, 20)
_IBAN = "PL61109010140000071219812874"
# Klucz kartoteki bez prefiksu PL (migracja 0026), tak jak go szuka program.
_KLUCZ_IBAN = "61109010140000071219812874"


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("przygotowanie"), nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst_testowy("przygotowanie"), obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    wstaw_rachunek_wlasny_domyslny(conn)
    # Kartoteka rachunku niesie walutę; zapłata z rachunku w złotych to warunek liczenia różnicy.
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN' WHERE iban_znormalizowany = ?", (_KLUCZ_IBAN,))
    conn.commit()
    yield cfg, conn
    conn.close()


def _faktura_zakupu_eur(
    conn: sqlite3.Connection,
    *,
    netto: str = "1000.00",
    vat: str = "230.00",
    brutto: str = "1230.00",
    kurs: str = "4,3100",
) -> int:
    """Domyślnie faktura 1000,00 EUR netto i 230,00 EUR VAT z kursem NBP 4,3100 z dnia poprzedzającego.
    Zakup z KSeF ma prawdziwy plik XML z P_16 = 2, bo bez pliku program odmawia odliczenia VAT."""
    sciezka_xml = plik_xml_zakupu(conn, "zakup")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp, status_walidacji_xsd
        ) VALUES ('KSEF-EUR', 'FZ EUR/2027', '1111111111', 'Dostawca sp. j.', ?,
                  ?, ?, ?, ?, ?, ?, ?, 'EUR', ?, 'hash-eur',
                  ?, '173/A/NBP/2027', 'ok')
        """,
        (NIP_TESTOWY, _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
         _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), netto, vat, brutto, sciezka_xml, kurs),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ EUR/2027', ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id


def _zadekretuj(cfg: Konfiguracja, conn: sqlite3.Connection, **faktura: str) -> tuple[int, int]:
    """Dekret zakupu w EUR; zwraca (id faktury, id rozrachunku). `faktura` nadpisuje kwoty i kurs faktury."""
    faktura_id = _faktura_zakupu_eur(conn, **faktura)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekret zakupu w EUR"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
    )
    assert wynik.rozrachunek_id is not None
    return faktura_id, wynik.rozrachunek_id


def _zaplac_z_wyciagu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, kwota: str, rachunek: str = _IBAN
) -> ksiegi_dokumenty.WynikDomkniecia:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES (?, ?, ?, 'Zapłata FZ EUR/2027', 'wyciag.mt940', 'mt940', ?, ?, 'pewne')
        """,
        (rachunek, _ZAPLATA.isoformat(), kwota, f"hash-eur-{kwota}", faktura_id),
    )
    conn.commit()
    return ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie zapłaty w EUR")
    )


def _dekret_roznicy(conn: sqlite3.Connection) -> list[tuple[str, str, Decimal]]:
    """Pozycje ostatniego dekretu, czyli dekretu różnicy kursowej, po numerze konta i stronie."""
    dekret_id = int(conn.execute("SELECT MAX(id) FROM dekret").fetchone()[0])
    return [(p.konto_numer, p.strona, p.kwota) for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)]


def _dekret_zaplaty(conn: sqlite3.Connection) -> list[tuple[str, str, Decimal]]:
    """Pozycje dekretu wpłaty z wyciągu, czyli dekretu o opisie `Wyciąg: <opis pozycji>`."""
    dekret_id = int(
        conn.execute("SELECT id FROM dekret WHERE opis = ?", ("Wyciąg: Zapłata FZ EUR/2027",)).fetchone()[0]
    )
    return [(p.konto_numer, p.strona, p.kwota) for p in ksiegi_dziennik.pozycje_dekretu(conn, dekret_id)]


def test_zaplata_wyzsza_w_zlotych_to_koszt_finansowy_755(spolka) -> None:
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)

    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")

    assert wynik.pominiete == ()
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
    # Różnica 5350,00 - 5301,30 = 48,70 zł: koszt finansowy po stronie Wn 755.
    assert _dekret_roznicy(conn) == [
        ("755", "Wn", Decimal("48.70")),
        ("130", "Ma", Decimal("48.70")),
    ]
    # Dekret zapłaty zdejmuje zobowiązanie po kursie z dnia powstania: 1230,00 EUR x 4,3100 = 5301,30 zł,
    # na podkoncie dostawcy 210.1111111111 (KONTO_DOSTAWCY z analityką po NIP-ie sprzedawcy 1111111111),
    # a nie na kwocie z wyciągu 5350,00 zł.
    assert _dekret_zaplaty(conn) == [
        ("210.1111111111", "Wn", Decimal("5301.30")),
        ("130", "Ma", Decimal("5301.30")),
    ]


def test_zaplata_nizsza_w_zlotych_zostaje_pominieta_i_faktura_otwarta(spolka) -> None:
    """Kwota mniejsza od zobowiązania w złotych: częściowa zapłata albo przychód kursowy.
    Z kwoty nie da się tego odróżnić, więc program nie zamyka faktury i nie księguje różnicy."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)

    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5250.00")

    assert wynik.domkniete == ()
    assert len(wynik.pominiete) == 1
    assert "mniejsza niż zobowiązanie" in wynik.pominiete[0].powod
    assert not ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony


def test_nadwyzka_ponad_dziesiec_procent_zobowiazania_zostaje_pominieta(spolka) -> None:
    """C196#12: przelew 6600,00 zł przypisany do jednej faktury, której zobowiązanie to 5301,30 zł.
    Ręcznie: nadwyżka 6600,00 - 5301,30 = 1298,70 zł, czyli 1298,70 / 5301,30 = 24,5% zobowiązania,
    więcej niż 10%. Kurs tak nie przesuwa, więc nadwyżka to najpewniej inna faktura w tym przelewie. Program
    nie księguje 755 i zostawia pozycję człowiekowi; liczba dekretów się nie zmienia."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-6600.00")

    assert wynik.domkniete == ()
    assert len(wynik.pominiete) == 1
    assert "więcej niż 10%" in wynik.pominiete[0].powod
    assert not ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_zaplata_z_rachunku_w_walucie_obcej_zostaje_pominieta(spolka) -> None:
    """Rachunek nie w złotych: program nie zna kursu zapłaty, więc pozycja zostaje człowiekowi."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR' WHERE iban_znormalizowany = ?", (_KLUCZ_IBAN,))
    conn.commit()

    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-1230.00")

    assert wynik.domkniete == ()
    assert len(wynik.pominiete) == 1
    assert "walucie obcej" in wynik.pominiete[0].powod
    assert not ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony


def test_zamkniecie_roku_odmawia_przy_niezaplaconym_zobowiazaniu_w_walucie(spolka) -> None:
    cfg, conn = spolka
    _zadekretuj(cfg, conn)
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    with pytest.raises(KsiegiError) as blad:
        ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id)

    assert blad.value.kod == "ksiegi.zamkniecie_waluta"
    assert not ksiegi_zamkniecie.czy_zamkniety(conn, okres.id)


def test_przypisanie_platnosci_w_spolce_zapisuje_fk_bez_wpisu_kpir(spolka) -> None:
    """`bank rozstrzygnij` w spółce przypisuje płatność z rachunku w złotych bez wpisu KPiR: różnicę liczy
    domknięcie rozrachunków, a wpisu KPiR nie ma (`roznica_w_kpir=False` w `uslugi.bank`)."""
    cfg, conn = spolka
    faktura_id, _rozrachunek_id = _zadekretuj(cfg, conn)
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
        ) VALUES (?, ?, '-5350.00', 'Zapłata FZ EUR/2027', 'wyciag.mt940', 'mt940', 'hash-rozstrzygniecie')
        """,
        (_IBAN, _ZAPLATA.isoformat()),
    )
    conn.commit()
    pozycja_id = db.wymagany_lastrowid(cur)

    uslugi_bank.zatwierdz_dopasowanie(
        cfg,
        conn,
        pozycja_id,
        faktura_id=faktura_id,
        typ="zakup",
        kontekst=kontekst_testowy("rozstrzygnięcie płatności"),
    )

    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == faktura_id
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_zaplata_po_dniu_bilansowym_nie_zamyka_zobowiazania_na_ten_dzien(spolka) -> None:
    """Zobowiązanie otwarte na 15.03.2027 jest na ten dzień otwarte, mimo zapłaty 20.03.2027.

    Liczba policzona ręcznie: 1230,00 EUR x 4,3100 = 5301,30 zł (kurs z dnia powstania). Rozliczenie
    z 20.03.2027 nie należy do stanu na 15.03.2027, więc rozrachunek jest tam otwarty w pełnej kwocie
    5301,30 zł i bez rozliczeń. Na koniec roku, po zapłacie, jest już zamknięty.
    """
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)
    _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")

    na_15_marca = ksiegi_rozrachunki.rozrachunki(conn, na_dzien=date(2027, 3, 15), tylko_otwarte=True)
    assert [(r.id, r.kwota, r.rozliczono) for r in na_15_marca] == [
        (rozrachunek_id, Decimal("5301.30"), Decimal("0")),
    ]
    assert ksiegi_rozrachunki.rozrachunki(conn, na_dzien=_KONIEC, tylko_otwarte=True) == []


def test_bramka_walutowa_przepuszcza_zaplate_przed_dniem_bilansowym(spolka) -> None:
    """R109#1: zapłata 20.03.2027 przed dniem bilansowym 31.12.2027 zdejmuje zobowiązanie ze stanu na ten dzień,
    więc bramka zamknięcia je przepuszcza. Ten sam okres z dniem bilansowym 15.03.2027 (przed zapłatą) to odmowa:
    1230,00 EUR x 4,3100 = 5301,30 zł jest tam otwarte w pełnej kwocie. Bramka działa na tym samym okresie,
    który dostaje `zamknij_okres`: test sprawdza sam warunek, bez uruchamiania całego zamknięcia."""
    cfg, conn = spolka
    faktura_id, _ = _zadekretuj(cfg, conn)
    _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")
    okres = ksiegi_model.okres_dla_daty(conn, _KONIEC)
    assert okres is not None

    ksiegi_zamkniecie._wymagaj_brak_zobowiazan_walutowych(conn, okres)

    przed_zaplata = replace(okres, data_do=date(2027, 3, 15))
    with pytest.raises(KsiegiError) as blad:
        ksiegi_zamkniecie._wymagaj_brak_zobowiazan_walutowych(conn, przed_zaplata)
    assert blad.value.kod == "ksiegi.zamkniecie_waluta"


def test_czesciowo_rozliczone_zobowiazanie_w_walucie_zostaje_pominiete(spolka) -> None:
    """R109#3: 1000,00 zł rozliczone ręcznie przed zapłatą z wyciągu 5350,00 zł. Ręcznie: pozostało 5301,30 - 1000,00 =
    4301,30 zł. Program nie liczy różnicy z pozostałej kwoty (5350,00 - 4301,30 = 1048,70 zł), tylko zostawia
    pozycję w `pominiete` z powodem gałęzi "już częściowo zapłacone" i nie zakłada dekretu."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn)
    reczna = ksiegi_dziennik.zaksieguj(
        conn,
        data_operacji=_ZAPLATA,
        data_zaksiegowania=_ZAPLATA,
        opis="Częściowa zapłata ręczna",
        pozycje=[
            ksiegi_dziennik.PozycjaDekretu("210.1111111111", "Wn", Decimal("1000.00")),
            ksiegi_dziennik.PozycjaDekretu("130", "Ma", Decimal("1000.00")),
        ],
    )
    zapis_id = next(z["id"] for z in ksiegi_dziennik.zapisy(conn, reczna) if z["konto_numer"] == "210.1111111111")
    ksiegi_rozrachunki.rozlicz(conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_id, kwota=Decimal("1000.00"))
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")

    assert wynik.domkniete == ()
    assert len(wynik.pominiete) == 1
    assert "już częściowo zapłacone" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    rozrachunek = ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)
    assert rozrachunek.rozliczono == Decimal("1000.00")
    assert not rozrachunek.rozliczony


def _obrot_konta(conn: sqlite3.Connection, konto: str, strona: str) -> Decimal:
    """Suma zapisów konta po stronie w złotych, razem ze storna (ujemne kwoty)."""
    suma = conn.execute(
        "SELECT COALESCE(SUM(kwota_grosze), 0) FROM zapis WHERE konto_numer = ? AND strona = ?",
        (konto, strona),
    ).fetchone()[0]
    return Decimal(int(suma)) / Decimal(100)


def _roznica_zaplaty(conn: sqlite3.Connection, zaplata_id: int) -> int:
    """Id dekretu różnicy kursowej powiązanej z tą zapłatą (migracja 0437)."""
    return int(
        conn.execute(
            "SELECT dekret_roznicy_id FROM dekret_roznicy_zaplaty WHERE dekret_zaplaty_id = ?", (zaplata_id,)
        ).fetchone()[0]
    )


def test_storno_zaplaty_razem_z_roznica_i_ponowna_zaplata_daje_130_i_755_raz(spolka) -> None:
    """Faktura 1000,00 EUR netto, bez VAT, po kursie NBP 4,2000: zobowiązanie 4200,00 zł. Zapłata z rachunku
    4300,00 zł daje dekret zapłaty 4200,00 zł i różnicę 100,00 zł (755 Wn, 130 Ma). Storno zapłaty zdejmuje oba
    dekrety w jednej transakcji, a ponowne domknięcie tej samej pozycji wyciągu księguje to samo.
    Ręcznie: na 130 Ma 4200 + 100 - (4200 + 100) + (4200 + 100) = 4300; na 755 Wn 100 - 100 + 100 = 100.
    Bez wiązania różnica zostaje po stornie: na 130 Ma wychodzi 4400, a na 755 Wn 200. Test czerwony bez poprawki."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn, netto="1000.00", vat="0.00", brutto="1000.00", kurs="4,2000")
    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-4300.00")
    zaplata_id = wynik.domkniete[0].dekret_id
    roznica_id = _roznica_zaplaty(conn, zaplata_id)
    assert _obrot_konta(conn, "130", "Ma") == Decimal("4300.00")
    assert _obrot_konta(conn, "755", "Wn") == Decimal("100.00")

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno zapłaty w EUR"),
        dekret_id=zaplata_id,
        data_zaksiegowania=_ZAPLATA,
        opis="Storno zapłaty FZ EUR/2027",
    )
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (roznica_id,)).fetchone()[0] == "stornowany"
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == Decimal("4200.00")
    assert _obrot_konta(conn, "130", "Ma") == Decimal("0.00")
    assert _obrot_konta(conn, "755", "Wn") == Decimal("0.00")

    ponownie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("ponowne domknięcie zapłaty w EUR")
    )
    assert [d.faktura_id for d in ponownie.domkniete] == [faktura_id]
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
    assert _obrot_konta(conn, "130", "Ma") == Decimal("4300.00")
    assert _obrot_konta(conn, "755", "Wn") == Decimal("100.00")


def test_ponowne_domkniecie_po_cofnij_nie_ksieguje_zaplaty_ani_roznicy_drugi_raz(spolka) -> None:
    """Zobowiązanie 1000,00 EUR po kursie 4,2000 to 4200,00 zł. Zapłata z rachunku 4300,00 zł: dekret zapłaty
    4200,00 zł i różnica 100,00 zł (755 Wn). `cofnij` zdejmuje tylko powiązanie, więc ponowne domknięcie zdejmuje
    4200,00 zł tą samą pozycją i nie księguje ani nowej wpłaty, ani nowej różnicy. Ręcznie: na 130 Ma 4300 raz, na 755 Wn 100 raz.
    Limit pozycji to 4300 − 100 = 4200, więc rozliczenie 4200 się mieści."""
    cfg, conn = spolka
    faktura_id, rozrachunek_id = _zadekretuj(cfg, conn, netto="1000.00", vat="0.00", brutto="1000.00", kurs="4,2000")
    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-4300.00")
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=wynik.domkniete[0].rozliczenie_id)
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).pozostalo == Decimal("4200.00")

    ponownie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("ponowne domknięcie po cofnięciu")
    )

    assert [d.faktura_id for d in ponownie.domkniete] == [faktura_id]
    assert ponownie.pominiete == ()
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).rozliczony
    assert _obrot_konta(conn, "130", "Ma") == Decimal("4300.00")
    assert _obrot_konta(conn, "755", "Wn") == Decimal("100.00")


def test_storno_samej_roznicy_kursowej_odmawia_ze_wskazaniem_zaplaty(spolka) -> None:
    """Różnica 48,70 zł przy zapłacie 5350,00 zł (jak w pierwszym teście). Storno samej różnicy odmawia kodem
    `ksiegi.roznica_kursowa_osobno`, wskazuje dekret zapłaty i nie zapisuje nic: różnica zostaje zatwierdzona."""
    cfg, conn = spolka
    faktura_id, _ = _zadekretuj(cfg, conn)
    wynik = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00")
    zaplata_id = wynik.domkniete[0].dekret_id
    roznica_id = _roznica_zaplaty(conn, zaplata_id)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.stornuj_dekret(
            conn,
            kontekst=kontekst_testowy("storno samej różnicy"),
            dekret_id=roznica_id,
            data_zaksiegowania=_ZAPLATA,
            opis="Storno różnicy osobno",
        )
    assert blad.value.kod == "ksiegi.roznica_kursowa_osobno"
    assert f"dekretem {zaplata_id}" in str(blad.value)
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (roznica_id,)).fetchone()[0] == "zatwierdzony"


def test_zaplata_sprzed_migracji_bez_wiazania_mowi_ze_roznice_stornuje_sie_osobno(spolka) -> None:
    """Zapłata sprzed migracji 0437 nie ma wiersza `dekret_roznicy_zaplaty`; w teście wiersz usuwam, żeby to
    zasymulować. Storno zapłaty przechodzi (program nie blokuje tego, na co prawo pozwala), a opis storna mówi, że
    dekret różnicy trzeba stornować osobno. Różnica zostaje zatwierdzona, a osobne storno już przechodzi, bo nie
    ma wiązania. Kwota nie jest dopasowywana: program nie zgaduje dekretu po kwocie."""
    cfg, conn = spolka
    faktura_id, _ = _zadekretuj(cfg, conn)
    zaplata_id = _zaplac_z_wyciagu(cfg, conn, faktura_id, "-5350.00").domkniete[0].dekret_id
    roznica_id = _roznica_zaplaty(conn, zaplata_id)
    conn.execute("DELETE FROM dekret_roznicy_zaplaty WHERE dekret_zaplaty_id = ?", (zaplata_id,))
    conn.commit()

    storno_id = uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno zapłaty sprzed migracji"),
        dekret_id=zaplata_id,
        data_zaksiegowania=_ZAPLATA,
        opis="Storno zapłaty",
    )
    opis_storna = conn.execute("SELECT opis FROM dekret WHERE id = ?", (storno_id,)).fetchone()[0]
    assert "nie ma zapisanego dekretu różnicy kursowej" in opis_storna
    assert "trzeba stornować osobno" in opis_storna
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (roznica_id,)).fetchone()[0] == "zatwierdzony"

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno różnicy osobno"),
        dekret_id=roznica_id,
        data_zaksiegowania=_ZAPLATA,
        opis="Storno różnicy osobno",
    )
    assert conn.execute("SELECT status FROM dekret WHERE id = ?", (roznica_id,)).fetchone()[0] == "stornowany"
