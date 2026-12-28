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
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_rejestr_vat_model import plik_xml_zakupu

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
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: mały podatnik na zaliczkach miesięcznych",
    )
    okres_id = ksiegi_model.okres_dla_daty(conn, _START).id
    yield cfg, conn, okres_id
    conn.close()


def _faktura_zakupu(
    conn: sqlite3.Connection, *, waluta: str = "PLN", kurs_nbp: str | None = None, tabela_nbp: str | None = None
) -> int:
    """Faktura zakupu netto 1000,00 i VAT 230,00 w walucie `waluta` (domyślnie złote, jak w testach dekretacji).

    Dla waluty obcej kwoty są w tej walucie, a kurs z faktury wygrywa przy dekretacji w dniu wystawienia."""
    sciezka_xml = plik_xml_zakupu(conn, "zakup-18f")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, hash_sha256_ksef,
            kurs_nbp, tabela_nbp, status_walidacji_xsd
        ) VALUES ('KSEF-18F', 'FZ 18F/2027', '1111111111', 'Dostawca sp. j.', ?,
                  ?, ?, ?, ?, '1000.00', '230.00', '1230.00', ?, ?, 'hash-18f', ?, ?, 'ok')
        """,
        (NIP_TESTOWY, _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(),
         _WYSTAWIENIE.isoformat(), _WYSTAWIENIE.isoformat(), waluta, sciezka_xml, kurs_nbp, tabela_nbp),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ 18F/2027', ?, 'ksef', 'faktura_zakupu', ?)
        """,
        (sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id


def _zadekretuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, waluta: str = "PLN", kurs_nbp: str | None = None,
    tabela_nbp: str | None = None, termin: date = _TERMIN,
) -> int:
    """Dekret zakupu z rozrachunkiem z terminem; zwraca id rozrachunku."""
    faktura_id = _faktura_zakupu(conn, waluta=waluta, kurs_nbp=kurs_nbp, tabela_nbp=tabela_nbp)
    wynik = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekret zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=termin,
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


def _zaplac(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, *, data: date = _ZAPLATA
) -> None:
    """Pozycja wyciągu z zapłatą 1230,00 zł dopasowana do faktury, domknięta przez księgi."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, '-1230.00', 'Zapłata FZ 18F/2027',
                  'wyciag.mt940', 'mt940', 'hash-18f-zaplata', ?, 'pewne')
        """,
        (data.isoformat(), faktura_id),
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
        cfg,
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
        cfg,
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


def test_zaplata_przed_terminem_zaliczki_odwraca_korekte_w_dniu_90(spolka) -> None:
    """Zapłata 05.07.2027 wypada przed terminem zaliczki za czerwiec (20.07.2027), więc zmniejszenie
    nie mogło wejść do zaliczki za czerwiec: odwrócenie idzie na 90. dzień (29.06.2027), a nie na dzień zapłaty."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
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
        cfg,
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
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 100000),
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
        "UPDATE rejestr_vat_zakup SET prawo_do_odliczenia = 'czesciowe', proporcja_odliczenia = '0.8', "
        "podstawa_czesciowego = 'art90' "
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
            cfg,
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
            cfg,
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
            cfg,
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
        cfg,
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


def test_wierzyciel_zaplata_przed_terminem_zaliczki_odwraca_przychod_w_dniu_90(spolka) -> None:
    cfg, conn, okres_id = spolka
    faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
    )

    _zaplac_sprzedaz(cfg, conn, faktura_id)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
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
        ("przychod_podatkowy_spoza_ksiag", "2027-06-29", 100000),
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
                cfg,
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
                cfg,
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
            cfg,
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
        cfg,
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
            cfg,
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
            cfg,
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
        cfg,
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

    # Odwrotna korekta po upływie limitu jest ujmowana: 1000,00 zł w okresie wpłaty (2027).
    # Dzisiaj w tym wywołaniu to dzień wpisu (2030), bo program odmawia wpisu z datą z przyszłości.
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po terminie, zapłata"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=po_limicie,
        na_dzien=po_limicie,
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 100000),
    ]


def _wyciag_czesc(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kwota: str,
    data: date,
    hash_pozycji: str,
    faktura_zakupu_id: int | None = None,
    faktura_sprzedazy_id: int | None = None,
) -> None:
    """Pozycja wyciągu na `kwota` (minus dla zapłaty zakupu) dopasowana do faktury i domknięta przez księgi.

    Rozliczenie idzie na tyle, ile pozycja pokrywa z salda, czyli może być częściowe."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
            hash_pozycji, faktura_zakupu_id, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES ('PL61109010140000071219812874', ?, ?, 'Część płatności', 'wyciag.mt940', 'mt940',
                  ?, ?, ?, 'pewne')
        """,
        (data.isoformat(), kwota, hash_pozycji, faktura_zakupu_id, faktura_sprzedazy_id),
    )
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie części")
    )
    assert len(wynik.domkniete) == 1


def test_czesciowe_zaplaty_zobowiazania_odwracaja_korekte_proporcjonalnie(spolka) -> None:
    """Zobowiązanie 1230,00 zł brutto (baza kosztowa 1000,00 zł), ulga 1000,00 zł od 90. dnia.

    Każda wpłata 615,00 zł odwraca 615 × 1000 / 1230 = 500,00 zł w dniu swojej wpłaty. Dwie wpłaty
    dają 500,00 zł + 500,00 zł = 1000,00 zł, czyli pełną korektę, a dochód z korekt wraca do zera."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )

    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 7, 5), hash_pozycji="hash-18f-czesc-1",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po pierwszej części"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 6),
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 50000),
    ]

    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 8, 5), hash_pozycji="hash-18f-czesc-2",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po drugiej części"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 8, 6),
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 50000),
        ("koszt_podatkowy_spoza_ksiag", "2027-08-05", 50000),
    ]
    assert uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 8, 6)) == ()
    assert uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id).suma_korekt == Decimal("0")


def test_trzy_wplaty_rozkladaja_korekte_bez_gubienia_grosza(spolka) -> None:
    """Saldo 1230,00 zł, korekta 1000,00 zł, wpłaty po 410,00 zł.

    Skumulowany cel: 1000 × 410 / 1230 = 333,33 zł, 1000 × 820 / 1230 = 666,67 zł, 1000 zł. Przyrosty
    w groszach: 33333, 33334, 33333, razem 100000. Zaokrąglając każdą wpłatę osobno, wyszłoby
    333,33 + 333,33 + 333,33 = 999,99 zł."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    for numer, data in enumerate((date(2027, 7, 5), date(2027, 8, 5), date(2027, 9, 5)), start=1):
        _wyciag_czesc(
            cfg, conn, kwota="-410.00", data=data, hash_pozycji=f"hash-18f-trzy-{numer}",
            faktura_zakupu_id=faktura_id,
        )

    ostatni_id = uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po trzech częściach"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 9, 6),
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 33333),
        ("koszt_podatkowy_spoza_ksiag", "2027-08-05", 33334),
        ("koszt_podatkowy_spoza_ksiag", "2027-09-05", 33333),
    ]
    assert ostatni_id == int(conn.execute("SELECT MAX(id) FROM roznica_podatkowa").fetchone()[0])
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ponownie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 9, 6),
            potwierdzam_warunki=True,
        )
    assert blad.value.kod == "cit.zly_dlug_ujeto"
    assert len(_roznice(conn)) == 4


def test_wierzyciel_czesciowa_wplata_odwraca_przychod_netto_proporcjonalnie(spolka) -> None:
    """Należność 1230,00 zł brutto (netto 1000,00 zł). Od 90. dnia przychód maleje o 1000,00 zł.

    Wpłata 1000,00 zł odwraca 1000 × 1000 / 1230 = 813,01 zł (813,0081 zł zaokrąglone do grosza).
    Reszty 230,00 zł nikt nie wpłaca, więc nie ma kolejnego odwrócenia. Suma korekt: −1000,00 + 813,01 = −186,99 zł."""
    cfg, conn, okres_id = spolka
    faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
    )
    _wyciag_czesc(
        cfg, conn, kwota="1000.00", data=_ZAPLATA, hash_pozycji="hash-18f-czesc-sprzedaz",
        faktura_sprzedazy_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela po części"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=_ZAPLATA,
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("przychod_niepodatkowy", "2027-06-29", 100000),
        ("przychod_podatkowy_spoza_ksiag", "2027-06-29", 81301),
    ]
    assert uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 12, 31)) == ()
    assert uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id).suma_korekt == Decimal("-186.99")


def test_cofniecie_wplaty_przed_wpisem_odmowa_gdy_ulga_ujeta(spolka) -> None:
    """Wpłata 615,00 zł przed wpisem. Saldo przy wpisie 615,00 zł, koszt 1000,00 zł daje
    615 × 1000 / 1230 = 500,00 zł. Cofnięcie tej wpłaty zmieniłoby podstawę wpisu, więc program odmawia."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 6, 1), hash_pozycji="hash-18f-przed-wpisem",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [("nkup", "2027-06-29", 50000)]

    (rozliczenie_id,) = [w.id for w in ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)]
    with pytest.raises(KsiegiError) as blad:
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)
    assert blad.value.kod == "ksiegi.rozliczenie_objete_ulga"
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 1


def _wpis_90_dnia_koszt_1000(cfg: Konfiguracja, conn: sqlite3.Connection, rozrachunek_id: int) -> None:
    """Wpis 90. dnia z kosztem 1000,00 zł, dzień wpisu 01.07.2027, korekta od 29.06.2027."""
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )


def test_wplata_po_wpisie_w_zamknietym_roku_daje_sie_cofnac(spolka) -> None:
    """Wpis 90. dnia w 2027 (korekta 1000,00 zł). Wpłata 615,00 zł 05.07.2027 jest po wpisie, więc nie należy do
    jego podstawy i nie ma odwrócenia. Ręcznie: granica 0, bez odwrócenia żaden wiersz ulgi nie wskazuje tej wpłaty.
    Po zamknięciu 2027 cofnięcie przechodzi, a wpis 90. dnia zostaje bez zmian (100 000 gr)."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    _wpis_90_dnia_koszt_1000(cfg, conn, rozrachunek_id)
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 7, 5), hash_pozycji="hash-18f-po-wpisie-zamknieta",
        faktura_zakupu_id=faktura_id,
    )
    (rozliczenie_id,) = [w.id for w in ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)]
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE nazwa = '2027'")
    conn.commit()

    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)

    assert ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id) == []
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [("nkup", "2027-06-29", 100000)]


def test_wplata_przed_wpisem_w_zamknietym_roku_odmowa_z_nazwana_droga(spolka) -> None:
    """Wpłata 615,00 zł przed wpisem należy do podstawy (saldo 615,00 zł), więc jej cofnięcie odmawia. Wpis leży
    w zamkniętym 2027, więc odmowa nazywa korektę zeznania za ten rok i nie kasuje różnicy: ewidencja zostaje."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 6, 1), hash_pozycji="hash-18f-przed-wpisem-zamkniety",
        faktura_zakupu_id=faktura_id,
    )
    _wpis_90_dnia_koszt_1000(cfg, conn, rozrachunek_id)
    (rozliczenie_id,) = [w.id for w in ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)]
    przed = _roznice(conn)
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE nazwa = '2027'")
    conn.commit()

    with pytest.raises(KsiegiError) as blad:
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)
    assert blad.value.kod == "ksiegi.rozliczenie_objete_ulga"
    assert "korekty zeznania za ten rok" in str(blad.value)
    assert "cit roznica usun" not in str(blad.value)
    assert _roznice(conn) == przed
    assert len(ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)) == 1


def test_odwrocenie_pozniejszej_wplaty_blokuje_cofniecie_wczesniejszej(spolka) -> None:
    """Wpis 90. dnia 1000,00 zł, dwie wpłaty po 615,00 zł po wpisie (A 05.07.2027, B 05.08.2027), obie z odwróceniem.
    Ręcznie: każda odwraca 615 × 1000 / 1230 = 500,00 zł. Odwrócenia liczą się narastająco, więc cofnięcie A
    jest blokowane przez jej własne odwrócenie i przez odwrócenie B. Po usunięciu obu odwróceń A daje się cofnąć,
    B zostaje powiązana bez odwrócenia; sam wpis 90. dnia nie jest ruszany."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    _wpis_90_dnia_koszt_1000(cfg, conn, rozrachunek_id)
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 7, 5), hash_pozycji="hash-18f-a-odwrocenie",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg, conn, kontekst=kontekst_testowy("ulga po A"), rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ, na_dzien=date(2027, 7, 6), potwierdzam_warunki=True,
    )
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 8, 5), hash_pozycji="hash-18f-b-odwrocenie",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg, conn, kontekst=kontekst_testowy("ulga po B"), rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ, na_dzien=date(2027, 8, 6), potwierdzam_warunki=True,
    )
    id_a, id_b = [w.id for w in ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)]
    roznica_a = int(conn.execute(
        "SELECT roznica_id FROM zly_dlug_cit WHERE rozliczenie_id = ?", (id_a,)).fetchone()[0])
    roznica_b = int(conn.execute(
        "SELECT roznica_id FROM zly_dlug_cit WHERE rozliczenie_id = ?", (id_b,)).fetchone()[0])
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-06-29", 50000),
        ("koszt_podatkowy_spoza_ksiag", "2027-08-05", 50000),
    ]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=id_a)
    assert blad.value.kod == "ksiegi.rozliczenie_objete_ulga"
    assert f"numer {roznica_a}" in str(blad.value)

    uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usuniecie odwrocenia B"), roznica_id=roznica_b)
    with pytest.raises(KsiegiError):
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=id_a)

    uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usuniecie odwrocenia A"), roznica_id=roznica_a)
    ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=id_a)
    assert [w.id for w in ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)] == [id_b]
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [("nkup", "2027-06-29", 100000)]


def test_usun_korekte_90_dnia_odmowa_dopoki_sa_odwrocenia(spolka) -> None:
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    wpis_id = uslugi_cit.ujmij_zly_dlug(
        cfg,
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
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po zapłacie"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=_ZAPLATA,
        potwierdzam_warunki=True,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.usun_roznice(conn, kontekst=kontekst_testowy("usunięcie"), roznica_id=wpis_id)
    assert blad.value.kod == "cit.zly_dlug_usun_odwrocenie"
    assert len(_roznice(conn)) == 2


def _zaplata_w_roku_nastepnym(cfg: Konfiguracja, conn: sqlite3.Connection) -> int:
    """Wpis 90. dnia (koszt 1000,00 zł) i pełna zapłata 1230,00 zł brutto 10.02.2028 w otwartym okresie 2028.

    Zwraca id faktury zakupu. Okres 2028 zakłada się tu, bo zapłata w 2028 musi mieć gdzie się księgować."""
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("przygotowanie 2028"), nazwa="2028",
        data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    _wyciag_czesc(
        cfg, conn, kwota="-1230.00", data=date(2028, 2, 10), hash_pozycji="hash-18f-2028",
        faktura_zakupu_id=faktura_id,
    )
    return faktura_id


def test_zaplata_w_roku_nastepnym_przed_zeznaniem_znosi_zmniejszenie_na_koniec_okresu(spolka) -> None:
    """Ręcznie: korekta 90. dnia 1000,00 zł w zeznańiu za 2027 (+1000,00), zapłata 10.02.2028 przed złożeniem
    zeznania 20.03.2028. Zmniejszenie nie może zostać w zeznańiu za 2027, więc odwrócenie 1000,00 zł idzie na
    ostatni dzień okresu 31.12.2027. Zeznanie za 2027: +1000,00 − 1000,00 = 0,00 zł."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplata_w_roku_nastepnym(cfg, conn)

    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po zapłacie w 2028"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=date(2028, 2, 10),
        na_dzien=date(2028, 2, 10),
        potwierdzam_warunki=True,
        zlozenie_zeznania=date(2028, 3, 20),
    )

    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-12-31", 100000),
    ]
    assert uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id).suma_korekt == Decimal("0")


def test_zaplata_w_roku_nastepnym_bez_dnia_zlozenia_odmowa_bez_zapisu(spolka) -> None:
    """Program nie zgaduje, czy zapłata była przed złożeniem zeznania: bez dnia złożenia to odmowa."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplata_w_roku_nastepnym(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga po zapłacie w 2028"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=date(2028, 2, 10),
            na_dzien=date(2028, 2, 10),
            potwierdzam_warunki=True,
        )
    assert blad.value.kod == "cit.zly_dlug_brak_zlozenia"
    assert len(_roznice(conn)) == 1


def test_zaplata_po_zlozeniu_zeznania_odwraca_korekte_w_dniu_wplaty(spolka) -> None:
    """Zeznanie za 2027 złożone 15.01.2028, zapłata 10.02.2028: zmniejszenie w zeznańiu za 2027 było
    dozwolone (ust. 5), więc odwrócenie idzie w dniu zapłaty, w 2028 (ust. 7)."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplata_w_roku_nastepnym(cfg, conn)

    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po zapłacie w 2028"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=date(2028, 2, 10),
        na_dzien=date(2028, 2, 10),
        potwierdzam_warunki=True,
        zlozenie_zeznania=date(2028, 1, 15),
    )

    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2028-02-10", 100000),
    ]
    assert uslugi_cit.dochod_podatkowy(conn, okres_id=okres_id).suma_korekt == Decimal("1000.00")


def test_kandydat_przed_wpisem_pokazuje_saldo_niezaplacone(spolka) -> None:
    """Etap 'dzien_90' pokazuje saldo niezapłacone 1230,00 zł, a nie kwotę ulgi: kwotę zwiększenia ustala koszt
    wpisany przy ujmowaniu, więc przed wpisem program jej nie zna (C110#6)."""
    from eliczydlo.klienci import polecenia

    cfg, conn, _okres_id = spolka
    _zadekretuj(cfg, conn)
    (kandydat,) = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=_DZIEN_90)
    assert kandydat.etap == "dzien_90"
    assert kandydat.kwota_do_ujecia is None
    assert polecenia.kwota_zlego_dlugu_tekst(kandydat) == "pozostało 1230,00 zł"


def test_kandydat_po_zaplacie_pokazuje_korekte_do_ujecia_a_nie_zero(spolka) -> None:
    """Po zapłacie 1230,00 zł saldo rozrachunku to 0,00 zł, ale korekta odwrotna czeka na ujęcie w kwocie
    1000,00 zł: przyrost celu przy pełnej wpłacie to 1000,00 × 1230,00 / 1230,00 = 1000,00 zł (C110#6)."""
    from eliczydlo.klienci import polecenia

    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=_DZIEN_90,
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplac(cfg, conn, faktura_id)

    (kandydat,) = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=_ZAPLATA)
    assert kandydat.etap == "rozliczenie"
    assert kandydat.pozostalo == Decimal("0")
    assert kandydat.kwota_do_ujecia == Decimal("1000.00")
    assert polecenia.kwota_zlego_dlugu_tekst(kandydat) == "korekta odwrotna do ujęcia 1000,00 zł"


def test_korekty_ulgi_nie_zmieniaja_przychodu_do_progu(spolka) -> None:
    """Art. 19 ust. 1 pkt 2 mierzy przychody roku. Korekta z art. 18f (tu: przychód niepodatkowy 1000,00 zł
    z ulgi wierzyciela) używa tego samego rodzaju co zwykła korekta przychodu, ale przychodu nie zmienia.
    Przychód do progu ma więc być równy przychodowi z ksiąg, a nie pomniejszony o 1000,00 zł."""
    from eliczydlo.podatki import cit as podatki_cit

    cfg, conn, okres_id = spolka
    _faktura_id, rozrachunek_id = _zadekretuj_sprzedaz(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
    )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    dzien = _DZIEN_90
    assert [(k[0], k[2]) for k in _roznice(conn)] == [("przychod_niepodatkowy", 100000)]
    assert podatki_cit.przychod_podatkowy_narastajaco(conn, okres=okres, na_dzien=dzien) == (
        podatki_cit.przychod_narastajaco(conn, okres=okres, na_dzien=dzien)
    )


def test_zaplacony_rozrachunek_odmawia_wpisu_bez_zmiany_ewidencji(spolka) -> None:
    """Rozrachunek 1230,00 zł już w całości zapłacony: ulga z art. 18f dotyczy tylko kwoty niezapłaconej, więc
    wpis odmawia (`cit.zly_dlug_zaplacony`) i ewidencja różnic zostaje taka sama."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    _zaplac(cfg, conn, faktura_id)
    przed = _roznice(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga po zapłacie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 7, 6),
            potwierdzam_warunki=True,
            koszt_tekst="1000,00",
        )
    assert blad.value.kod == "cit.zly_dlug_zaplacony"
    assert _roznice(conn) == przed


def test_etap_rozliczenia_bez_wplaty_odmawia_bez_zmiany_ewidencji(spolka) -> None:
    """Po wpisie 90. dnia bez żadnej wpłaty nie ma korekty odwrotnej do ujmowania (`cit.zly_dlug_niezaplacony`).
    Ręcznie: korekty odwrotne idą za wpłaty po 90. dniu, a wpłat nie było, więc zero nowych wierszy."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    przed = _roznice(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("rozliczenie bez wpłaty"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 7, 1),
            potwierdzam_warunki=True,
        )
    assert blad.value.kod == "cit.zly_dlug_niezaplacony"
    assert _roznice(conn) == przed


def test_zamkniety_okres_odmawia_wpisu_bez_zmiany_ewidencji(spolka) -> None:
    """Okres 2027 zamknięty i CIT-8 za 2027 złożony: korekta z art. 18f wchodzi do zeznania za ten rok, więc program odmawia
    (`cit.zly_dlug_okres_zamkniety`) i nic nie zapisuje. Odmowa wymaga złożonego CIT-8 za 2027; sama pieczęć
    jej nie daje (`test_zamknieta_bez_cit8_przyjmuje_korekte_art_18f`). Status ustawiony wprost w bazie, bo `zamknij_okres`
    wymaga dnia po końcu roku i pełnego zamknięcia ksiąg; ten test sprawdza tylko odmowę przed zapisem."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?", (okres_id,))
    conn.commit()
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-03-02", okres="2027")
    przed = _roznice(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga w zamkniętym okresie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 7, 1),
            potwierdzam_warunki=True,
            koszt_tekst="1000,00",
        )
    assert blad.value.kod == "cit.zly_dlug_okres_zamkniety"
    assert _roznice(conn) == przed


def test_zamknieta_bez_cit8_przyjmuje_korekte_art_18f(spolka) -> None:
    """Okres 2027 zamknięty pieczęcią, CIT-8 za 2027 jeszcze niezłożony: korekta z art. 18f na dzień 1.07.2027
    wchodzi do zeznania za 2027, bo zeznanie jeszcze nie poszło, więc program ją przyjmuje (pieczęć nie blokuje).
    Ręcznie: nkup z 90. dnia (29.06.2027) na 100 000 gr, czyli 1000,00 zł bazy kosztowej."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?", (okres_id,))
    conn.commit()
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga w zamkniętym okresie bez CIT-8"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [("nkup", "2027-06-29", 100000)]


def test_wplata_w_zamknietym_roku_nie_blokuje_wplaty_w_otwartym(spolka) -> None:
    """Ulga wpisana w 2027. Częściowa wpłata 615,00 zł 10.10.2027 (rok 2027 jeszcze otwarty), potem 2027 zamknięty,
    otwarty 2028, a druga wpłata 615,00 zł 10.02.2028. Zeznanie za 2027 złożone 15.01.2028, przed drugą wpłatą.
    Ręcznie: 1000,00 zł × 615,00 / 1230,00 = 500,00 zł na każdą wpłatę, czyli 50 000 gr. Korekta pierwszej wpłaty
    wypada w zamkniętym 2027, więc zostaje na liście do korekty zeznania (poza programem). Druga wchodzi w 2028
    w dniu wpłaty. Przed poprawką odmowa obejmowała obie, a druga nie była ujęta.
    Drugie wywołanie nie ma już czego ująć: odmowa nazywa zamknięty okres 2027."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 10, 10), hash_pozycji="hash-18f-czesc-2027",
        faktura_zakupu_id=faktura_id,
    )
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE nazwa = '2027'")
    conn.commit()
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-01-15", okres="2027")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("przygotowanie 2028"), nazwa="2028",
        data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2028, 2, 10), hash_pozycji="hash-18f-czesc-2028",
        faktura_zakupu_id=faktura_id,
    )

    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po drugiej wpłacie"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=date(2028, 2, 10),
        na_dzien=date(2028, 2, 10),
        potwierdzam_warunki=True,
        zlozenie_zeznania=date(2028, 1, 15),
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2028-02-10", 50000),
    ]

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga po drugiej wpłacie, ponownie"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=date(2028, 2, 10),
            na_dzien=date(2028, 2, 10),
            potwierdzam_warunki=True,
            zlozenie_zeznania=date(2028, 1, 15),
        )
    assert blad.value.kod == "cit.zly_dlug_okres_zamkniety"
    assert "„2027”" in str(blad.value)
    assert len(_roznice(conn)) == 2


def test_kwartalne_zaliczki_odwracaja_zmniejszenie_do_konca_kwartalu(spolka) -> None:
    """Spółka na zaliczkach kwartalnych (art. 25 ust. 1b i 1c). Termin zobowiązania 30.04.2027, więc 90. dzień
    to 29.07.2027: maj 31 dni, czerwiec 30, lipiec 29, razem 90. Lipiec to III kwartał, a zaliczka za ten kwartał
    płatna jest do 20.10.2027. Zapłata 25.08.2027 jest po 20.08.2027 (termin zaliczki za lipiec, gdyby zaliczki
    były miesięczne), ale przed 20.10.2027, więc zmniejszenie nie weszło do zaliczki za kwartał i odwrócenie
    idzie na 90. dzień (29.07.2027), a nie na dzień zapłaty. Korekta zobowiązania 1230,00 zł brutto to
    koszt 1000,00 zł (100000 gr), a pełna zapłata odwraca ją w całości."""
    cfg, conn, _okres_id = spolka
    conn.execute("UPDATE profil_cit SET czestotliwosc_zaliczek = 'kwartalna' WHERE obowiazuje_do IS NULL")
    conn.commit()
    rozrachunek_id = _zadekretuj(cfg, conn, termin=date(2027, 4, 30))
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 30),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _zaplac(cfg, conn, faktura_id, data=date(2027, 8, 25))
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po zapłacie"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 8, 25),
        potwierdzam_warunki=True,
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-07-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2027-07-29", 100000),
    ]


# --- Rozrachunek z bilansu otwarcia: bez faktury z dekretem, kwotę i datę faktury podaje człowiek ---

_NIP_BILANSU = "1111111111"
_TERMIN_BILANSU = date(2027, 1, 10)  # 90. dzień: 21 + 28 + 31 + 10 = 90 dni od terminu, czyli 10.04.2027
_DZIEN_90_BILANSU = "2027-04-10"


def _rozrachunek_z_bilansu(conn: sqlite3.Connection, okres_id: int, *, rodzaj: str) -> int:
    """Rozrachunek bez faktury: saldo 1230,00 zł z bilansu otwarcia, termin 10.01.2027.

    Zobowiązanie: Wn 130 (bank), Ma 210.<NIP>. Należność: Wn 200.<NIP>, Ma 800. Zapis nie ma dokumentu faktury,
    więc program nie zna ani daty faktury, ani części kosztowej."""
    konto = ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
        conn,
        nip=_NIP_BILANSU,
        obowiazuje_od=_START,
        konto_syntetyczne="210" if rodzaj == "zobowiazanie" else "200",
    )
    kwota = Decimal("1230.00")
    if rodzaj == "zobowiazanie":
        pozycje = [PozycjaBilansuOtwarcia("130", "Wn", kwota), PozycjaBilansuOtwarcia(konto, "Ma", kwota)]
    else:
        pozycje = [PozycjaBilansuOtwarcia(konto, "Wn", kwota), PozycjaBilansuOtwarcia("800", "Ma", kwota)]
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn, kontekst=kontekst_testowy("bilans otwarcia"), okres_id=okres_id, pozycje=pozycje
    )
    zapis_id = int(
        conn.execute(
            "SELECT z.id FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE d.rodzaj = 'bilans_otwarcia' AND z.konto_numer = ?",
            (konto,),
        ).fetchone()[0]
    )
    return uslugi_ksiegi.otworz_rozrachunek(
        conn, kontekst=kontekst_testowy("rozrachunek z bilansu"), zapis_id=zapis_id, termin=_TERMIN_BILANSU
    )


def test_zobowiazanie_z_bilansu_ujmuje_ulge_z_podana_data_faktury(spolka) -> None:
    """Zobowiązanie 1230,00 zł z bilansu otwarcia, 90. dzień 10.04.2027. Bez dekretu program nie zna daty
    faktury ani kosztu, więc podaje je człowiek: koszt 1000,00 zł, faktura z 27.12.2026 (limit do 31.12.2028).
    Ręcznie: zwiększenie podstawy o 1000,00 zł w dniu 90. (10.04.2027), saldo w chwili wpisu 1230,00 zł (123 000 gr).
    Stary kod: odmowa `cit.zly_dlug_koszt_brak`, bo nie ma faktury z dekretem."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="zobowiazanie")

    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga z bilansu"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 5, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
        data_faktury=date(2026, 12, 27),
    )

    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [("nkup", _DZIEN_90_BILANSU, 100000)]
    assert tuple(conn.execute(
        "SELECT etap, podstawa_grosze FROM zly_dlug_cit WHERE rozrachunek_id = ?", (rozrachunek_id,)
    ).fetchone()) == ("dzien_90", 123000)
    kandydaci = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 5, 1))
    assert rozrachunek_id not in [k.rozrachunek_id for k in kandydaci]


def test_zobowiazanie_z_bilansu_bez_daty_faktury_odmowa_bez_zapisu(spolka) -> None:
    """Bez daty faktury nie da się sprawdzić limitu dwóch lat (art. 18f ust. 10 pkt 2), więc program odmawia
    przed zapisem i prosi o datę. Stary kod: odmowa `cit.zly_dlug_koszt_brak`, a kod daty nie istnieje."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="zobowiazanie")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga bez daty faktury"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 5, 1),
            potwierdzam_warunki=True,
            koszt_tekst="1000,00",
        )
    assert blad.value.kod == "cit.zly_dlug_data_faktury"
    assert _roznice(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM zly_dlug_cit").fetchone()[0] == 0


def test_zobowiazanie_z_bilansu_faktura_sprzed_dwoch_lat_odmowa(spolka) -> None:
    """Faktura z 01.06.2024: limit dwóch lat licząc od końca roku wystawienia to 31.12.2026, a wpis jest 01.05.2027.
    Program sprawdza rejestr na dzień wpisu (01.05.2027), więc 2 lata są znane. Stary kod sprawdzał rejestr na dzień
    faktury (2024), którego rejestr nie zna, i kończył się błędem rejestru zamiast odmową ulgi."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="zobowiazanie")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga po dwóch latach"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 5, 1),
            potwierdzam_warunki=True,
            koszt_tekst="1000,00",
            data_faktury=date(2024, 6, 1),
        )
    assert blad.value.kod == "cit.zly_dlug_2_lata"
    assert _roznice(conn) == []


def test_naleznosc_z_bilansu_ujmuje_przychod_netto_podany_recznie(spolka) -> None:
    """Należność 1230,00 zł z bilansu otwarcia bez faktury. Człowiek podaje przychód netto 1000,00 zł i datę
    faktury; proporcji do brutto nie ma. Ręcznie: 1000,00 zł na 10.04.2027 jako przychód niepodatkowy
    (art. 18f ust. 1 pkt 1). Stary kod: odmowa `cit.zly_dlug_przychod_brak`."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="naleznosc")

    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga wierzyciela z bilansu"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 5, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
        data_faktury=date(2026, 12, 27),
    )

    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("przychod_niepodatkowy", _DZIEN_90_BILANSU, 100000)
    ]


def test_bez_faktury_kwota_brak_i_zakres_odmowa_bez_zapisu(spolka) -> None:
    """Zobowiązanie bez faktury z 1230,00 zł salda: brak kwoty to `cit.zly_dlug_koszt_nie_podano`, a kwota
    poza zakresem od 0,01 do salda (`0`, `1230,01`) to `cit.zly_dlug_koszt_zakres`. Komunikat nie każe
    dekretować faktury. Stary kod: `cit.zly_dlug_koszt_brak` we wszystkich tych przypadkach."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="zobowiazanie")
    przypadki = ((None, "cit.zly_dlug_koszt_nie_podano"), ("0", "cit.zly_dlug_koszt_zakres"),
                 ("1230,01", "cit.zly_dlug_koszt_zakres"))
    for koszt, kod in przypadki:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_cit.ujmij_zly_dlug(
                cfg,
                conn,
                kontekst=kontekst_testowy("ulga bez kwoty"),
                rozrachunek_id=rozrachunek_id,
                dzisiaj=_DZISIAJ,
                na_dzien=date(2027, 5, 1),
                potwierdzam_warunki=True,
                koszt_tekst=koszt,
                data_faktury=date(2026, 12, 27),
            )
        assert blad.value.kod == kod
    assert _roznice(conn) == []


def test_naleznosc_z_bilansu_bez_kwoty_odmowa_nie_dotyczy(spolka) -> None:
    """Należność bez faktury bez kwoty to `cit.zly_dlug_koszt_nie_podano`, nie `cit.zly_dlug_koszt_nie_dotyczy`:
    pole kwoty dotyczy tu przychodu netto. Stary kod: `cit.zly_dlug_przychod_brak`."""
    cfg, conn, okres_id = spolka
    rozrachunek_id = _rozrachunek_z_bilansu(conn, okres_id, rodzaj="naleznosc")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_cit.ujmij_zly_dlug(
            cfg,
            conn,
            kontekst=kontekst_testowy("ulga wierzyciela bez kwoty"),
            rozrachunek_id=rozrachunek_id,
            dzisiaj=_DZISIAJ,
            na_dzien=date(2027, 5, 1),
            potwierdzam_warunki=True,
            data_faktury=date(2026, 12, 27),
        )
    assert blad.value.kod == "cit.zly_dlug_koszt_nie_podano"
    assert _roznice(conn) == []


def test_lista_kandydatow_czyta_ewidencje_ulg_jednym_zapytaniem(spolka) -> None:
    """Pięćdziesiąt zobowiązań z bilansu otwarcia, każde 100,00 zł, bez ujętej ulgi. Każdy ma termin
    10.01.2027, więc 90. dzień (10.04.2027) minął przed datą listy 01.05.2027: 50 kandydatów na etapie
    `dzien_90`. Lista czyta `zly_dlug_cit` raz, bez względu na liczbę rozrachunków: 1 zapytanie.
    Stary kod: `_etapy_ujete` na każdy rozrachunek, czyli 50 zapytań z tabeli ulgi."""
    cfg, conn, okres_id = spolka
    konta = [
        ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
            conn, nip=str(1000000000 + i), obowiazuje_od=_START, konto_syntetyczne="210"
        )
        for i in range(50)
    ]
    pozycje = [PozycjaBilansuOtwarcia("130", "Wn", Decimal("5000.00"))]
    pozycje += [PozycjaBilansuOtwarcia(konto, "Ma", Decimal("100.00")) for konto in konta]
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn, kontekst=kontekst_testowy("bilans otwarcia"), okres_id=okres_id, pozycje=pozycje
    )
    rozrachunki_ids = [
        uslugi_ksiegi.otworz_rozrachunek(
            conn,
            kontekst=kontekst_testowy("rozrachunek z bilansu"),
            zapis_id=int(
                conn.execute(
                    "SELECT z.id FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
                    "WHERE d.rodzaj = 'bilans_otwarcia' AND z.konto_numer = ?",
                    (konto,),
                ).fetchone()[0]
            ),
            termin=_TERMIN_BILANSU,
        )
        for konto in konta
    ]

    zapytania: list[str] = []
    conn.set_trace_callback(lambda sql: zapytania.append(sql) if "FROM zly_dlug_cit" in sql else None)
    try:
        kandydaci = uslugi_cit.kandydaci_zlych_dlugow(conn, na_dzien=date(2027, 5, 1))
    finally:
        conn.set_trace_callback(None)

    assert len(zapytania) == 1
    assert sorted(k.rozrachunek_id for k in kandydaci) == sorted(rozrachunki_ids)
    assert {k.etap for k in kandydaci} == {"dzien_90"}
def test_zlozony_cit8_przy_otwartym_okresie_nie_blokuje_wplaty_w_nowszym_roku(spolka) -> None:
    """Ta sama ulga i dwie wpłaty po 615,00 zł co w teście wyżej, ale 2027 NIE jest zamknięty pieczęcią: ma złożony
    CIT-8 (zeznanie 15.01.2028). Wpłata z 2027 nie wchodzi do korekty, a wpłata z 2028 wchodzi jak zwykle.
    Ręcznie: 1000,00 zł × 615,00 / 1230,00 = 500,00 zł na każdą wpłatę, czyli 50 000 gr.
    Przed poprawką odmowa była po pieczęci, więc wpłata z 2027 zapisywała się do zamkniętego roku albo odmawiała całości."""
    cfg, conn, _okres_id = spolka
    rozrachunek_id = _zadekretuj(cfg, conn)
    faktura_id = int(conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0])
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=_DZISIAJ,
        na_dzien=date(2027, 7, 1),
        potwierdzam_warunki=True,
        koszt_tekst="1000,00",
    )
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2027, 10, 10), hash_pozycji="hash-18f-otwarty-2027",
        faktura_zakupu_id=faktura_id,
    )
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2028-01-15", okres="2027")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst_testowy("przygotowanie 2028"), nazwa="2028",
        data_od=date(2028, 1, 1), data_do=date(2028, 12, 31),
    )
    _wyciag_czesc(
        cfg, conn, kwota="-615.00", data=date(2028, 2, 10), hash_pozycji="hash-18f-otwarty-2028",
        faktura_zakupu_id=faktura_id,
    )
    uslugi_cit.ujmij_zly_dlug(
        cfg,
        conn,
        kontekst=kontekst_testowy("ulga po drugiej wpłacie, 2027 z CIT-8"),
        rozrachunek_id=rozrachunek_id,
        dzisiaj=date(2028, 2, 10),
        na_dzien=date(2028, 2, 10),
        potwierdzam_warunki=True,
        zlozenie_zeznania=date(2028, 1, 15),
    )
    assert [(k[0], k[1], k[2]) for k in _roznice(conn)] == [
        ("nkup", "2027-06-29", 100000),
        ("koszt_podatkowy_spoza_ksiag", "2028-02-10", 50000),
    ]
