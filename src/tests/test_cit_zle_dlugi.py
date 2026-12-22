"""Ulga na złe długi z art. 18f CIT: wpis człowieka, korekta w dniu 90. dnia i odwrotna po zapłacie.

Wartości liczone ręcznie z przepisu:
* faktura zakupu netto 1000,00 zł, VAT 230,00 zł, brutto 1230,00 zł, termin 31.03.2027;
* 90 dni liczy się od pierwszego dnia po terminie (art. 18f ust. 11), więc 90. dzień to
  1.04 + 89 dni = 29.06.2027 (kwiecień 30, maj 31, czerwiec 29 dni: 30 + 31 + 29 = 90);
* dłużnik zwiększa podstawę o 1000,00 zł w zeznaniu za rok, w którym upłynęło 90 dni
  (ust. 1 pkt 2 i ust. 6), a po zapłacie zmniejsza ją w roku zapłaty (ust. 8). Kwota to netto:
  VAT naliczony odliczony nie jest kosztem (art. 12 ust. 4 pkt 9), więc 230,00 zł zostaje poza korektą.
* saldo 615,00 zł brutto po częściowej zapłacie to 500,00 zł netto (615 × 1000 / 1230).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_WYSTAWIENIE = date(2027, 3, 10)
_TERMIN = date(2027, 3, 31)
_DZIEN_90 = date(2027, 6, 29)
_ZAPLATA = date(2027, 7, 5)
_DZISIAJ = date(2027, 12, 31)  # dzień wpisu w testach: nie wcześniej niż każda data wpisu


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection, int]:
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
    okres_id = ksiegi_model.okres_dla_daty(conn, _START).id
    yield cfg, conn, okres_id
    conn.close()


def _faktura_zakupu(
    conn: sqlite3.Connection, *, waluta: str = "PLN", kurs_nbp: str | None = None, tabela_nbp: str | None = None
) -> int:
    """Faktura zakupu netto 1000,00 i VAT 230,00 w walucie `waluta` (domyślnie złote, jak w testach dekretacji).

    Dla waluty obcej kwoty są w tej walucie, a kurs z faktury wygrywa przy dekretacji w dniu wystawienia."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp
        ) VALUES ('KSEF-18F', 'FZ 18F/2027', '1111111111', 'Dostawca sp. j.', ?,
                  ?, ?, ?, ?, '1000.00', '230.00', '1230.00', ?, 'zakup.xml', 'hash-18f', ?, ?)
        """,
        (NIP_TESTOWY, _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
         _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), waluta, kurs_nbp, tabela_nbp),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ 18F/2027', 'zakup.xml', 'ksef', 'faktura_zakupu', ?)
        """,
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _zadekretuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, waluta: str = "PLN", kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
) -> int:
    """Dekret zakupu z rozrachunkiem z terminem; zwraca id rozrachunku."""
    faktura_id = _faktura_zakupu(conn, waluta=waluta, kurs_nbp=kurs_nbp, tabela_nbp=tabela_nbp)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekret zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        kursy_client=None,
    )
    assert wynik.rozrachunek_id is not None
    return wynik.rozrachunek_id


def _zadekretuj_sprzedaz(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[int, int]:
    """Faktura sprzedaży 1000,00 netto i 230,00 VAT (brutto 1230,00 zł), zadekretowana z terminem.

    Zwraca (id faktury, id rozrachunku należności). Należność to wierzytelność wierzyciela."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
        ) VALUES ('FV/2027/18F', 2027, 18, ?, ?, ?, '1111111111', 'Kontrahent sp. j.', 'vat',
                  '1000.00', '230.00', '1230.00', 'przyjeta', 'online', 'sprzedaz.xml')
        """,
        (_WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), NIP_TESTOWY),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00', '1000.00', '23', '230.00', '1230.00')
        """,
        (faktura_id,),
    )
    conn.execute(
        """
        INSERT INTO dokument (
            rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
            kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
        ) VALUES ('faktura_sprzedazy', 'FV/2027/18F', '1111111111', ?, '1230.00',
                  'sprzedaz.xml', 'wystawienie', 'faktura_sprzedazy', ?)
        """,
        (_WYSTAWIENIE.isoformat(), faktura_id),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy("dekret sprzedaży"), faktura_id=faktura_id, termin=_TERMIN
    )
    assert wynik.rozrachunek_id is not None
    return faktura_id, wynik.rozrachunek_id


def _zaplac_sprzedaz(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> None:
    """Wpływ z wyciągu 1230,00 zł dopasowany do faktury sprzedaży, domknięty przez księgi."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '1230.00', 'Wpłata FV 2027/18F',
                  'wyciag.mt940', 'mt940', 'hash-18f-wplata', ?, 'pewne')
        """,
        (_ZAPLATA.isoformat(), faktura_id),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie sprzedaży")
    )
    assert len(wynik.domkniete) == 1


def _zaplac(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> None:
    """Pozycja wyciągu z zapłatą 1230,00 zł dopasowana do faktury, domknięta przez księgi."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '-1230.00', 'Zapłata FZ 18F/2027',
                  'wyciag.mt940', 'mt940', 'hash-18f-zaplata', ?, 'pewne')
        """,
        (_ZAPLATA.isoformat(), faktura_id),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie")
    )
    assert len(wynik.domkniete) == 1


def _roznice(conn: sqlite3.Connection) -> list[tuple[str, str, int, str]]:
    return [
        (str(r[0]), str(r[1]), int(r[2]), str(r[3]))
        for r in conn.execute(
            "SELECT rodzaj, data_ujecia, kwota_grosze, podstawa_prawna "
            "FROM roznica_podatkowa ORDER BY id"
        ).fetchall()
    ]


def test_dzien_90_zwieksza_nkup_o_zobowiazanie_w_zeznaniu_za_rok(spolka) -> None:
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)

    roznica_id = uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )

    # Zobowiązanie brutto 1230,00 zł, koszt netto 1000,00 zł: nkup, data ujęcia to 90. dzień,
    # a podstawa cytuje ust. 1 pkt 2.
    assert _roznice(conn) == [("nkup", "2027-06-29", 100000, _roznice(conn)[0][3])]
    assert "art. 18f ust. 1 pkt 2" in _roznice(conn)[0][3]
    zlany = conn.execute(
        "SELECT etap, roznica_id FROM zly_dlug_cit WHERE rozrachunek_id = ?", (rozrachunek_id,)
    ).fetchone()
    assert (zlany[0], int(zlany[1])) == ("dzien_90", roznica_id)


def test_zwiekszenie_dziala_na_zaliczke_dopiero_od_90_dnia(spolka) -> None:
    """Wpływ na zaliczkę CIT: korekta wchodzi do dochodu narastająco od okresu 90. dnia."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )

    przed = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=date(2027, 6, 28))
    po = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=date(2027, 6, 29))
    assert przed.suma_korekt == Decimal("0")
    assert po.suma_korekt == Decimal("1000.00")


def test_zaplata_po_wpisie_odwraca_korekte_w_dniu_zaplaty(spolka) -> None:
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )

    _zaplac(cfg, conn, faktura_id)
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga po zapłacie"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=_ZAPLATA,
        potwierdzam_warunki=True,
    )

    korekty = _roznice(conn)
    assert [(k[0], k[1], k[2]) for k in korekty] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-07-05", 100000),
    ]
    assert "art. 18f ust. 8" in korekty[1][3]
    # Po odwróceniu roczny dochód z korekt wraca do zera: zapłata w tym samym roku.
    roczny = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert roczny.suma_korekt == Decimal("0")


def test_czesc_salda_po_zaplacie_liczy_proporcjonalnie_do_kosztu(spolka) -> None:
    """Saldo 615,00 zł brutto z faktury 1230,00 zł brutto (VAT 230,00 zł odliczony, baza 1000,00 zł).

    Cała baza jest kosztem: 615 × 1000 / 1230 = 500,00 zł. Koszt 600,00 zł: 615 × 600 / 1230 = 300,00 zł.
    """
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("615.00"), "1000,00") == Decimal("500.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1000") == Decimal("1000.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("615.00"), "600") == Decimal("300.00")


def test_vat_nieodliczony_wchodzi_do_bazy_kosztowej(spolka) -> None:
    """Bez odliczenia VAT baza to brutto 1230,00 zł: całe saldo daje 1230,00 zł, a koszt 1000,00 zł daje 1000,00 zł."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    conn.execute(
        "UPDATE rejestr_vat_zakup SET prawo_do_odliczenia = 'brak', proporcja_odliczenia = NULL "
        "WHERE faktura_zakupu_id = (SELECT id FROM faktura_zakupu)"
    )
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1230,00") == Decimal("1230.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1000") == Decimal("1000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1230,01")
    assert blad.value.kod == "cit.zly_dlug_koszt_zakres"


def test_koszt_w_zlotych_z_faktury_w_walucie_liczy_baze_po_kursie_dekretu(spolka) -> None:
    """Faktura 1000,00 EUR netto i 230,00 EUR VAT, kurs 4,3000 z faktury, VAT odliczony.

    Ręcznie w złotych: netto 4300,00 zł, VAT 989,00 zł, brutto 5289,00 zł, baza kosztowa 4300,00 zł
    (5289 − 989). Koszt wpisywany w złotych: całe saldo 5289,00 zł i koszt 860,00 zł daje 860,00 zł;
    połowa salda 2644,50 zł i ten sam koszt daje 2644,50 × 860 / 5289 = 430,00 zł. Koszt 4300,01 zł
    ponad bazę odmawia z bazą podaną w złotych, a nie w euro."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn, waluta="EUR", kurs_nbp="4,3000", tabela_nbp="173/A/NBP/2027")
    assert ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).kwota == Decimal("5289.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("5289.00"), "860,00") == Decimal("860.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("2644.50"), "860") == Decimal("430.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("5289.00"), "4300") == Decimal("4300.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("5289.00"), "4300,01")
    assert blad.value.kod == "cit.zly_dlug_koszt_zakres"
    assert "4300.00 zł" in str(blad.value)


def test_czesciowe_odliczenie_vat_zmienia_baze_kosztowa(spolka) -> None:
    """Odliczenie VAT w 80 %: VAT odliczony to 230,00 × 0,8 = 184,00 zł, baza 1230,00 − 184,00 = 1046,00 zł.

    Koszt 1046,00 zł przechodzi, 1046,01 zł odmawia. Saldo 615,00 zł z kosztem 500,00 zł daje
    615 × 500 / 1230 = 250,00 zł, a nie 500,00 zł jak przy pełnym odliczeniu."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    conn.execute(
        "UPDATE rejestr_vat_zakup SET prawo_do_odliczenia = 'czesciowe', proporcja_odliczenia = '0.8' "
        "WHERE faktura_zakupu_id = (SELECT id FROM faktura_zakupu)"
    )
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1046") == Decimal("1046.00")
    assert uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("615.00"), "500") == Decimal("250.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit._kwota_kosztowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00"), "1046,01")
    assert blad.value.kod == "cit.zly_dlug_koszt_zakres"
    assert "1046.00 zł" in str(blad.value)


def test_brak_faktury_zakupu_odmowa_zamiast_zgadywania(spolka) -> None:
    cfg, conn, _okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit._kwota_kosztowa_zle_dlugu(conn, 999, Decimal("615.00"), "1000")
    assert blad.value.kod == "cit.zly_dlug_koszt_brak"


def test_przed_90_dniem_odmowa_bez_zapisu(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("za wcześnie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 6, 28),  # 89. dzień: ulga jeszcze nie przysługuje
            potwierdzam_warunki=True,
        )
    assert blad.value.kod == "cit.zly_dlug_przed_90"
    assert _roznice(conn) == []


def test_wpis_z_przyszla_data_odmowa_bez_zapisu(spolka) -> None:
    """Dzisiaj 28.06.2027, 90. dzień od terminu 31.03.2027 to 29.06.2027. Wpis na 29.06.2027 nie może
    wejść dzisiaj: dekret ujmie ulgę przed czasem, a wpis czeka na dzień, który jeszcze nie nadszedł."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("przyszla data"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=date(2027, 6, 28),
            na_dzien=date(2027, 6, 29),
            potwierdzam_warunki=True,
        )
    assert blad.value.kod == "cit.zly_dlug_przyszla_data"
    assert _roznice(conn) == []


def test_bez_potwierdzenia_warunkow_odmowa_bez_zapisu(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("bez potwierdzenia"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 7, 1),
            potwierdzam_warunki=False,
        )
    assert blad.value.kod == "cit.zly_dlug_warunki"
    assert _roznice(conn) == []


def test_kandydaci_pokazuja_rozrachunek_dopiero_po_90_dniach(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)

    assert uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 6, 28)) == ()
    kandydaci = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 6, 29))
    assert [(k.rozrachunek_id, k.rodzaj, k.etap, k.dzien_90) for k in kandydaci] == [
        (rozrachunek_id, "zobowiazanie", "dzien_90", _DZIEN_90)
    ]
    assert kandydaci[0].pozostalo == Decimal("1230.00")


# --- Strona wierzyciela: należność z faktury sprzedaży, przychód netto ---


def test_wierzyciel_dzien_90_zmniejsza_przychod_o_netto(spolka) -> None:
    """VAT należny nie jest przychodem, więc 90. dnia zmniejsza się o netto 1000,00 zł, a nie o brutto 1230,00 zł."""
    cfg, conn, okres_id = spolka
    _faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)

    kandydaci = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 6, 29))
    assert [(k.rodzaj, k.etap, k.pozostalo) for k in kandydaci] == [
        ("naleznosc", "dzien_90", Decimal("1230.00"))
    ]

    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
    )

    korekty = _roznice(conn)
    assert [(k[0], k[1], k[2]) for k in korekty] == [("przychod_niepodatkowy", "2027-06-29", 100000)]
    assert "art. 18f ust. 1 pkt 1" in korekty[0][3]
    dochod = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id, na_dzien=date(2027, 6, 29))
    assert dochod.suma_korekt == Decimal("-1000.00")


def test_wierzyciel_zaplata_odwraca_przychod_w_dniu_zaplaty(spolka) -> None:
    cfg, conn, okres_id = spolka
    faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
    )

    _zaplac_sprzedaz(cfg, conn, faktura_id)
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela po zapłacie"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=_ZAPLATA,
        potwierdzam_warunki=True,
    )

    korekty = _roznice(conn)
    assert [(k[0], k[1], k[2]) for k in korekty] == [
        ("przychod_niepodatkowy", "2027-06-29", 100000),
        ("przychod_podatkowy_spoza_ksiag", "2027-07-05", 100000),
    ]
    assert "art. 18f ust. 7" in korekty[1][3]
    # Zapłata w tym samym roku zdejmuje korektę: roczny suma korekt wraca do zera.
    roczny = uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id)
    assert roczny.suma_korekt == Decimal("0")


def test_wierzyciel_czesc_salda_liczy_netto_proporcjonalnie(spolka) -> None:
    # Saldo 615,00 zł brutto z faktury 1000,00 netto i 1230,00 brutto: 500,00 zł przychodu netto.
    cfg, conn, _okres_id = spolka
    _faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    assert uslugi_cit._kwota_przychodowa_zle_dlugu(conn, rozrachunek_id, Decimal("615.00")) == Decimal("500.00")
    assert uslugi_cit._kwota_przychodowa_zle_dlugu(conn, rozrachunek_id, Decimal("1230.00")) == Decimal("1000.00")


def test_wierzyciel_bez_faktury_sprzedazy_odmowa(spolka) -> None:
    cfg, conn, _okres_id = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit._kwota_przychodowa_zle_dlugu(conn, 999, Decimal("615.00"))
    assert blad.value.kod == "cit.zly_dlug_przychod_brak"


# --- Kwota kosztowa zobowiązania wpisywana przez człowieka: brak, zakres, pole nie dotyczy ---


def test_zobowiazanie_bez_kosztu_odmowa_bez_zapisu(spolka) -> None:
    """Program nie zgaduje udziału kosztowego: brak albo pusty napis to odmowa, nie cała kwota."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    for brak in (None, "   "):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.ujmij_zly_dlug(
                conn,
                kontekst=kontekst_testowy("bez kosztu"),
                rozrachunek_id=rozrachunek_id,
                dzisiaj=_DZISIAJ,
                na_dzien=date(2027, 7, 1),
                potwierdzam_warunki=True,
                koszt_tekst=brak,
            )
        assert blad.value.kod == "cit.zly_dlug_koszt_nie_podano"
    assert "1000" in str(blad.value)
    assert _roznice(conn) == []


def test_koszt_zerowy_albo_ponad_baze_odmowa_bez_zapisu(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    for zly in ("0", "0,00", "1230,01", "999,999"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.ujmij_zly_dlug(
                conn,
                kontekst=kontekst_testowy("koszt poza zakresem"),
                rozrachunek_id=rozrachunek_id,
                dzisiaj=_DZISIAJ,
                na_dzien=date(2027, 7, 1),
                potwierdzam_warunki=True,
                koszt_tekst=zly,
            )
        assert blad.value.kod == "cit.zly_dlug_koszt_zakres"
    assert _roznice(conn) == []


def test_wierzyciel_z_kosztem_odmowa_bez_zapisu(spolka) -> None:
    """Pole kosztu dotyczy zobowiązania; przy należności podana wartość to odmowa, nie ciche pominięcie."""
    cfg, conn, _okres_id = spolka
    _faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("wierzyciel z kosztem"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 7, 1),
            potwierdzam_warunki=True,
            koszt_tekst="1000",
        )
    assert blad.value.kod == "cit.zly_dlug_koszt_nie_dotyczy"
    assert _roznice(conn) == []


def test_etap_rozliczenia_z_kosztem_odmowa(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000",
    )
    _zaplac(cfg, conn, faktura_id)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("ulga po zapłacie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=_ZAPLATA,
            potwierdzam_warunki=True,
            koszt_tekst="1000",
        )
    assert blad.value.kod == "cit.zly_dlug_koszt_nie_dotyczy"
    assert [k[0] for k in _roznice(conn)] == ["nkup"]


def test_korekta_po_zaplacie_nie_ma_limitu_dwoch_lat(spolka) -> None:
    """Art. 18f ust. 10 pkt 2 ogranicza pierwszą korektę. Odwrotna po zapłacie (ust. 8) terminu nie ma,
    więc po jego upływie odmawia tylko pierwsza, a druga nadal jest na liście."""
    cfg, conn, _ = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    po_limicie = date(2030, 1, 15)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            conn,
            kontekst=kontekst_testowy("ulga po terminie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=po_limicie,
            na_dzien=po_limicie,
            potwierdzam_warunki=True,
            koszt_tekst="1000,00",
        )
    assert blad.value.kod == "cit.zly_dlug_2_lata"
    assert uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=po_limicie) == ()

    uslugi_cit.ujmij_zly_dlug(
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplac(cfg, conn, int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0]))

    (kandydat,) = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=po_limicie)
    assert kandydat.etap == "rozliczenie"
