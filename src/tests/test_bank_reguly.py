"""Testy reguł bankowych pozycji wyciągu bez faktury (`bank.reguly`,
migracja 0059) i decyzji o propozycji (`uslugi.bank`).

Rozpoznanie wyłącznie po twardych cechach: mikrorachunek podatkowy z
NIP podatnika, rachunek składkowy ZUS z configu `[zus]`, reguła tytułu
zapisana przez użytkownika. Propozycja niczego nie księguje — wpłatę
tworzy ta sama usługa co `podatki wplata dodaj` i tylko po decyzji
właściciela; okres i rodzaj wpłaty nieznane z tytułu są odmawiane, nie
zgadywane."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.bank import model as bank_model
from eliczydlo.bank import mt940
from eliczydlo.bank import reguly as bank_reguly
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.bledy import BankError
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import mikrorachunek, wplaty
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_bank_mt940 import PRZYKLAD_PROSTY
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny

#: Rachunek składkowy ZUS configu testowego (cyfry z fixture ekranu
#: Rachunki bankowe; rozpoznanie porównuje cyfry, nie waliduje klucza).
NRS_TESTOWY = "61 1090 1014 0000 0712 1981 2874"
NRS_CYFRY = NRS_TESTOWY.replace(" ", "")

MIKRO = mikrorachunek.numer(NIP_TESTOWY)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Rachunek własny domyślny w pozycjach ("PL0") z walutą PLN: bez niej propozycja nie powstaje.
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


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
            "zus": {"rachunek_skladkowy": NRS_TESTOWY},
        },
    )


@pytest.fixture
def cfg_spolki(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa spółka", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "zus": {"rachunek_skladkowy": NRS_TESTOWY},
        },
    )


def _pozycja(
    conn: sqlite3.Connection,
    *,
    kwota: Decimal,
    opis: str,
    rachunek: str | None = None,
    data_waluty: str = "2026-11-07",
) -> int:
    nadpisania: dict[str, Any] = dict(
        kwota=kwota,
        opis=opis,
        data_waluty=data_waluty,
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    if rachunek is not None:
        nadpisania["kontrahent_rachunek"] = rachunek
    return _dodaj_pozycje(conn, **nadpisania)


# --- odczyt okresu i rodzaju wpłaty z tytułu -----------------------------


def test_tytul_z_symbolem_i_okresem_miesiecznym():
    rodzaj_wplaty, okres, _ = bank_reguly._z_tytulu("Zaliczka PPL 26M11 / NIP 1122003017", podatek=True)
    assert rodzaj_wplaty == "zaliczka_pit"
    assert okres == "2026-11"


def test_tytul_jpk_v7m_i_vat_7():
    assert bank_reguly._z_tytulu("JPK-V7M 26M11 / NIP 1122003017", podatek=True)[0] == "vat"
    assert bank_reguly._z_tytulu("VAT-7 2611 — zostaje odczytany okres", podatek=True)[0] == "vat"


def test_tytul_kwartalny_nie_daje_okresu_miesiecznego():
    """Okres kwartalny `26K1` nie ma RRRR-MM: zamiana na miesiąc byłaby
    zgadywaniem, więc okres zostaje nieznany."""
    _, okres, _ = bank_reguly._z_tytulu("Zaliczka CIT za I kwartał 26K1", podatek=True)
    assert okres is None


def test_tytul_jpk_v7k_kwartalny_daje_vat_i_miesiac_trzeciego_kwartalu():
    """Kwartalny przelew VAT (`podatki.mikrorachunek.tytul_przelewu`:
    symbol JPK-V7K i okres `RRKk`) rozpoznawany jest jak miesięczny JPK-V7M.

    Cytaty ze źródła (sprawdzone w tekście aktów przez API ELI Sejmu):
    - Dz.U. 2026 poz. 1263 (jednolity tekst ustawy o VAT), art. 103 ust. 2:
      „Podatnicy, o których mowa w art. 99 ust. 2 i 3, są obowiązani, bez
      wezwania naczelnika urzędu skarbowego, do obliczania i wpłacania
      podatku za okresy kwartalne w terminie do 25. dnia miesiąca
      następującego po kwartale, w którym powstał obowiązek podatkowy, na
      rachunek urzędu skarbowego, z zastrzeżeniem ust. 3 i 4 oraz art. 33."
      Kwartalnik płaci więc RAZ za kwartał, a ewidencja wpłat programu
      prowadzi wpłatę kwartału za miesiąc 3 kwartału — `26K03` to III
      kwartał 2026, czyli `2026-09` (3 × 3), a `26K1`/`26K01` to I kwartał,
      czyli `2026-03`.
    - Dz.U. 2025 poz. 1305 (wykaz rodzajów wpłat na mikrorachunek, część
      III, Lp. 1): „JPK-V7K wynikający z deklaracji kwartalnej o podatku od
      towarów i usług" (Lp. 2: JPK-V7M — miesięcznej; Lp. 5: VAT-7K —
      kwartalnej dla podatku od towarów i usług); od nowego rozporządzenia
      (Dz.U. 2026 poz. 1510, wykaz część IV, Lp. 1) symbol jest ten sam.
    - Dz.U. 2026 poz. 537 (objaśnienia do wzoru polecenia przelewu, pole 11):
      „Należy wpisać, jakiego okresu dotyczy dokonywana wpłata (bez znaków
      rozdzielających): R – rok, K – kwartał, M – miesiąc"; przykład
      objaśnień: „za 3 kwartał 2025 r., należy wpisać – 25K03"."""
    assert bank_reguly._z_tytulu("JPK-V7K 26K03 / NIP 1122003017", podatek=True)[:2] == (
        "vat",
        "2026-09",
    )
    # Skrócona postać okresu kwartału (jedna cyfra) też jest z rozporządzenia.
    assert bank_reguly._z_tytulu("JPK-V7K 26K3 / NIP 1122003017", podatek=True)[:2] == (
        "vat",
        "2026-09",
    )
    assert bank_reguly._z_tytulu("JPK-V7K 26K01", podatek=True)[:2] == ("vat", "2026-03")
    # Dawny symbol kwartalnej deklaracji VAT daje tę samą klasę wpłaty.
    assert bank_reguly._z_tytulu("VAT-7K 26K03", podatek=True)[:2] == ("vat", "2026-09")


def test_tytul_jpk_v7k_bez_okresu_kwartalu_daje_rodzaj_bez_okresu():
    """Symbol kwartalny sam w sobie nie wymyśla okresu: bez `RRKk` propozycja
    dostaje rodzaj `vat` z pustym okresem, jak miesięczny JPK-V7M bez `RRM M`;
    okres użytkownik podaje przy zatwierdzaniu."""
    assert bank_reguly._z_tytulu("JPK-V7K / NIP 1122003017", podatek=True)[:2] == (
        "vat",
        None,
    )


def test_tytul_kwartalny_zaliczki_pit_i_cit_daje_rodzaj_i_ostatni_miesiac_kwartalu():
    """Mały podatnik płaci zaliczki kwartalne PIT (art. 44 ust. 3g i 3h ustawy o PIT)
    albo CIT (art. 25 ust. 1b ustawy o CIT). Symbol z okresem kwartału `RRKk` daje rodzaj
    i okres tak jak kwartalny VAT i ryczałt: zaliczka idzie w ewidencji na ostatni miesiąc
    kwartału (`zaliczki_sposob.koniec_kwartalu`). Liczby policzone ręcznie: `26K03` to III
    kwartał, 3 × 3 = 09, czyli 2026-09; `26K1` to I kwartał, 1 × 3 = 03, czyli 2026-03."""
    assert bank_reguly._z_tytulu("Zaliczka PPL 26K03 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_pit",
        "2026-09",
    )
    assert bank_reguly._z_tytulu("Zaliczka CIT 26K03 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_cit",
        "2026-09",
    )
    assert bank_reguly._z_tytulu("PIT 26K1", podatek=True)[:2] == ("zaliczka_pit", "2026-03")
    # Kwartał bez symbolu tuż przy nim nie daje rodzaju: odczyt idzie tylko z sąsiedniego tokenu.
    assert bank_reguly._z_tytulu("Zaliczka CIT za I kwartał 26K1", podatek=True)[:2] == (None, None)
    # Okres roczny w tym samym tytule obok kwartału: dwa różne okresy, odczyt nie jest jednoznaczny.
    assert bank_reguly._z_tytulu("PPL 26K03 26R", podatek=True)[:2] == (None, None)
    # Kwartał spoza 1-4 nie daje okresu i zatrzymuje rodzaj.
    assert bank_reguly._z_tytulu("PPL 26K5", podatek=True)[:2] == (None, None)


def test_tytul_kwartalnej_zaliczki_pit_daje_okres_konca_kwartalu():
    """Kwartalna zaliczka PIT (art. 44 ust. 6 ustawy o PIT) jest płatna za ostatni miesiąc kwartału. Tytuł
    `PPL 26K03` (III kwartał) daje rodzaj `zaliczka_pit` i okres 2026-09 (3 × 3), a `PIT 26K01` (skala) daje 2026-03."""
    assert bank_reguly._z_tytulu("Zaliczka PPL 26K03 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_pit",
        "2026-09",
    )
    assert bank_reguly._z_tytulu("PIT 26K01 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_pit",
        "2026-03",
    )
    assert bank_reguly._z_tytulu("PPL 26K1", podatek=True)[:2] == ("zaliczka_pit", "2026-03")


def test_tytul_niejednoznaczny_nie_daje_niczego():
    rodzaj_wplaty, okres, opis = bank_reguly._z_tytulu("PPL 26M10 i JPK-V7M 26M11", podatek=True)
    assert rodzaj_wplaty is None
    assert okres is None
    assert "jednoznacznie" in opis


def test_tytul_dla_zus_i_prowizji_nie_daje_zdania_o_rodzaju_ani_okresie():
    # ZUS ma stały rodzaj i nie ma okresu, prowizja nie ma rodzaju wpłaty: tytuł
    # nic do uzasadnienia nie wnosi, więc opis zostaje pusty (bez „nie da się odczytać”).
    assert bank_reguly._z_tytulu("DRA 26M11 PPL", podatek=False) == (None, None, "")


def test_tytul_pusty():
    assert bank_reguly._z_tytulu("", podatek=True) == (
        None,
        None,
        "Tytuł przelewu jest pusty, więc nie mówi ani okresu, ani rodzaju wpłaty.",
    )


# --- rozpoznanie po twardych cechach ------------------------------------


def test_mikrorachunek_podatkowy_rozpoznany_jako_podatek(cfg, conn):
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO
    )
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn))
    assert propozycja is not None
    assert propozycja.rodzaj == "podatek"
    assert propozycja.rodzaj_wplaty == "zaliczka_pit"
    assert propozycja.okres == "2026-11"
    assert propozycja.kwota == Decimal("1073.00")
    assert propozycja.data_wplaty == "2026-11-07"
    assert "mikrorachunkiem" in propozycja.uzasadnienie


def test_mikrorachunek_tylko_w_opisie_przelewu_rozpoznany(cfg, conn):
    """Bank może wpisać mikrorachunek w opis `:86:` zamiast w pole odbiorcy.
    Sam tytuł `PPL 26M11` nie daje propozycji, więc trafienie dowodzi odczytu z opisu."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-1073.00"), opis=f"PPL 26M11 NIP 1122003017 PL {MIKRO}"
    )
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    assert wiersz["kontrahent_rachunek"] is None
    propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn))
    assert propozycja is not None
    assert propozycja.rodzaj == "podatek" and propozycja.rodzaj_wplaty == "zaliczka_pit"
    assert "mikrorachunkiem" in propozycja.uzasadnienie


def test_rachunek_składkowy_zus_rozpoznany_bez_rodzaju(cfg, conn):
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn))
    assert propozycja is not None
    assert propozycja.rodzaj == "zus"
    assert propozycja.rodzaj_wplaty is None  # rodzaj wybiera właściciel, tytuł go nie podaje
    assert propozycja.okres is None  # ZUS: okres nie z tytułu (uwaga 13)
    assert "składkowym" in propozycja.uzasadnienie


def test_regula_tytulu_daje_prowizje_bez_cechy_rachunku(cfg, conn):
    regula_id = bank_reguly.wstaw_regule(
        conn,
        wzorzec="Prowizja za prowadzenie rachunku",
        rodzaj="prowizja",
        etykieta="Prowizja bankowa",
    )
    pozycja_id = _pozycja(
        conn,
        kwota=Decimal("-15.00"),
        opis="PROWIZJA ZA PROWADZENIE RACHUNKU wrzesień",
        rachunek=None,
    )
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn))
    assert propozycja is not None
    assert propozycja.rodzaj == "prowizja"
    assert propozycja.rodzaj_wplaty is None
    assert propozycja.okres is None  # prowizja nie ma okresu
    assert "reguły" in propozycja.uzasadnienie
    bank_reguly.usun_regule(conn, regula_id)


def test_wplyw_i_pozycja_bez_cech_nie_maja_propozycji(cfg, conn):
    # wpływ od kontrahenta — droga dopasowania do faktur, nie propozycji
    wplyw = _pozycja(conn, kwota=Decimal("1230.00"), opis="PPL 26M11", rachunek=MIKRO)
    # wypływ na obcy rachunek bez reguły
    obcy = _pozycja(conn, kwota=Decimal("-100.00"), opis="Wynagrodzenie Biuro+ Sp. z o.o.", rachunek="90101010123456789012345678")
    wiersze = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id IN (?, ?)",
        (wplyw, obcy),
    ).fetchall()
    assert all(bank_reguly.zbadaj(cfg, w, bank_reguly.reguly(conn)) is None for w in wiersze)


def test_bez_nrs_w_configu_nie_ma_rozpoznania_zus(conn):
    """Pusty rachunek składkowy to BRAK CECHY, nie zgadywanie: ta sama
    pozycja na rachunku ZUS nie dostaje propozycji, dopóki właściciel nie
    wpisze numeru do configu."""
    cfg_bez_nrs = Konfiguracja(
        katalog_glowny=Path("/tmp"),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    assert bank_reguly.zbadaj(cfg_bez_nrs, wiersz, bank_reguly.reguly(conn)) is None


# --- reguły: CRUD i walidacja -------------------------------------------


def test_regula_normalizuje_wzorzec_i_odmawia_powtorzenia(conn):
    id_pierwszej = bank_reguly.wstaw_regule(
        conn, wzorzec="  Prowizja   bankowa  ", rodzaj="prowizja", etykieta=""
    )
    regula = bank_reguly.reguly(conn)[0]
    assert regula.wzorzec == "prowizja bankowa"
    assert regula.etykieta == "prowizja bankowa"  # pusta etykieta = sam wzorzec
    assert regula.aktywna is True
    with pytest.raises(BankError, match="już istnieje"):
        bank_reguly.wstaw_regule(
            conn, wzorzec="prowizja bankowa", rodzaj="prowizja", etykieta="druga"
        )
    bank_reguly.usun_regule(conn, id_pierwszej)
    assert bank_reguly.reguly(conn) == ()
    with pytest.raises(BankError, match="nie istnieje"):
        bank_reguly.usun_regule(conn, id_pierwszej)


def test_regula_odmawia_pustego_wzorca_i_nieznanego_rodzaju(conn):
    with pytest.raises(BankError, match="nie może być pusta"):
        bank_reguly.wstaw_regule(conn, wzorzec="   ", rodzaj="prowizja", etykieta="")
    with pytest.raises(BankError, match="Rodzaj reguły"):
        bank_reguly.wstaw_regule(conn, wzorzec="x", rodzaj="cos", etykieta="")


# --- lista propozycji ---------------------------------------------------


def test_propozycje_wykluczaja_dopasowane_i_rozstrzygniete(cfg, conn):
    _dodaj_pozycje(
        conn,
        kwota=Decimal("-1073.00"),
        opis="PPL 26M11 / NIP 1122003017",
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-11-07",
    )
    # dopasowana do faktury sprzedaży (ręcznie, jak `bank rozstrzygnij`)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' "
        "WHERE id = (SELECT MIN(id) FROM wyciag_pozycja)",
        (faktura_id,),
    )
    pozycja_decyzja = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    bank_reguly.zapisz_decyzje(
        conn,
        pozycja_decyzja,
        decyzja="odrzucona",
        rodzaj=None,
        okres=None,
        data_wplaty=None,
    )
    pozycja_zycia = _pozycja(conn, kwota=Decimal("-555.00"), opis="PPL 26M12", rachunek=MIKRO)
    propozycje = bank_reguly.propozycje(cfg, conn)
    assert [p.pozycja_id for p in propozycje] == [pozycja_zycia]


def test_propozycje_zawezaja_okresem_daty_waluty(cfg, conn):
    listopad = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    _pozycja(
        conn,
        kwota=Decimal("-1073.00"),
        opis="PPL 26M12",
        rachunek=MIKRO,
        data_waluty="2026-12-05",
    )
    propozycje = bank_reguly.propozycje(cfg, conn, okres="2026-11")
    assert [p.pozycja_id for p in propozycje] == [listopad]


# --- decyzje użytkownika (usługi) ---------------------------------------


def test_zatwierdzenie_podatku_z_rachunku_w_euro_odmawia_bez_wplaty(cfg, conn):
    """Przelew 1073,00 z rachunku w euro to kwota w EUR. Wpłata podatku jest w złotych i program nie przelicza
    kwot, więc zatwierdzenie odmawia: bez wpłaty i bez decyzji. Przed poprawką wpłata 1073,00 zł powstawała."""
    _rachunek_wlasny(conn, "PL9", "EUR")
    pozycja_id = _dodaj_pozycje(
        conn,
        rachunek_wlasny="PL9",
        kwota=Decimal("-1073.00"),
        opis="PPL 26M11 / NIP 1122003017",
        kontrahent_rachunek=MIKRO,
        data_waluty="2026-11-07",
    )
    with pytest.raises(BankError, match="nie przelicza kwot") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("przelew w euro"))
    assert wyjatek.value.kod == "bank.propozycja_waluta"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_zatwierdzenie_ppe_tworzy_zaliczke_ryczaltu(cfg, conn):
    # Symbol PPE (wykaz MF, część II, Lp. 21) z okresem miesięcznym to zaliczka ryczałtu: propozycja
    # ma rodzaj `zaliczka_ryczaltu` i zatwierdzenie tworzy wpłatę tego rodzaju, a nie zaliczkę PIT.
    assert bank_reguly._z_tytulu("PPE 26M08 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_ryczaltu",
        "2026-08",
    )
    assert bank_reguly._z_tytulu("PPE 26K03 / NIP 1122003017", podatek=True)[:2] == (
        "zaliczka_ryczaltu",
        "2026-09",
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPE 26M08 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("zatwierdzenie propozycji ryczałtu")
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["zaliczka_ryczaltu"]
    assert wynik.okres == "2026-08"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU)[0]
    assert wiersz.id == wynik.wplaty[0].wplata_id
    assert wiersz.okres == "2026-08"
    assert wiersz.kwota == Decimal("1073.00")


def test_zatwierdzenie_pit8ar_z_podanym_rodzajem_tworzy_wplate(cfg, conn):
    # PIT-8AR (zryczałtowany podatek od zlecenia, art. 30 ust. 1 pkt 5a ustawy o PIT) płaci płatnik, więc rodzaj
    # jest na liście JDG i spółki. Tytuł bez symbolu daje propozycję bez rodzaju i okresu: zatwierdzenie z podanym rodzajem
    # i okresem tworzy wpłatę na 200,00 zł (rachunek mikrorachunku), a nie odmawia.
    pozycja_id = _pozycja(conn, kwota=Decimal("-200.00"), opis="Zlecenie 08/2026 podatek", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("PIT-8AR z przelewu"),
        okres="2026-08",
        rodzaj_wplaty=wplaty.RODZAJ_ZALICZKA_PIT8AR,
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["zaliczka_pit8ar"]
    assert wynik.okres == "2026-08"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT8AR)[0]
    assert wiersz.id == wynik.wplaty[0].wplata_id
    assert wiersz.okres == "2026-08"
    assert wiersz.kwota == Decimal("200.00")


def test_zatwierdzenie_podatku_z_okresem_z_tytulu_tworzy_wplate(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("zatwierdzenie propozycji podatku"),
    )
    assert wynik.rodzaj == "podatek"
    assert [w.rodzaj for w in wynik.wplaty] == ["zaliczka_pit"]
    assert wynik.okres == "2026-11"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)[0]
    assert wiersz.okres == "2026-11"
    assert wiersz.data_wplaty == date(2026, 11, 7)
    assert wiersz.kwota == Decimal("1073.00")
    assert "pozycja wyciągu" in (wiersz.uwagi or "")
    decyzja = bank_reguly.decyzja_pozycji(conn, pozycja_id)
    assert decyzja["decyzja"] == "zatwierdzona"
    assert [w["wplata_id"] for w in bank_reguly.wplaty_decyzji(conn, pozycja_id)] == [wynik.wplaty[0].wplata_id]
    assert pozycja_id not in [p.pozycja_id for p in bank_reguly.propozycje(cfg, conn)]


def test_propozycja_kwartalnego_vat_ma_rodzaj_i_okres_kwartalu_z_tytulu(cfg, conn):
    """Kwartalny przelew VAT jest dla rozpoznania tak samo czytelny jak
    miesięczny: cecha mikrorachunku daje rodzaj `podatek`, a tytuł
    `JPK-V7K 26K03` daje rodzaj wpłaty `vat` i okres kwartału `2026-09`
    (III kwartał 2026 → miesiąc 3 kwartału; Dz.U. 2026 poz. 1263, art. 103
    ust. 2 — cytat w test_tytul_jpk_v7k_kwartalny_daje_vat_i_miesiac_
    trzeciego_kwartalu)."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-2540.00"), opis="JPK-V7K 26K03 / NIP 1122003017", rachunek=MIKRO
    )
    propozycja = bank_reguly.zbadaj(
        cfg, _wiersz(conn, pozycja_id), bank_reguly.reguly(conn)
    )
    assert propozycja is not None
    assert propozycja.rodzaj == "podatek"
    assert propozycja.rodzaj_wplaty == "vat"
    assert propozycja.okres == "2026-09"
    assert "odczytano rodzaj wpłaty „vat”" in propozycja.uzasadnienie
    assert "okres 2026-09" in propozycja.uzasadnienie


def test_zatwierdzenie_kwartalnego_vat_tworzy_wplate_za_miesiac_trzeciego_kwartalu(cfg, conn):
    """Zatwierdzenie idzie tą samą usługą co miesięczny przelew: wpłata
    rodzaju `vat` ląduje w ewidencji za miesiąc 3 kwartału (`2026-09`), czyli
    tam, gdzie `uslugi.zaleglosci` i `uslugi.podatki.dane_platnosci` pytają
    o wpłatę kwartalnika. Cytat przepisu: Dz.U. 2026 poz. 1263, art. 103
    ust. 2 — patrz test_tytul_jpk_v7k_kwartalny_daje_vat_i_miesiac_
    trzeciego_kwartalu."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-2540.00"), opis="JPK-V7K 26K03 / NIP 1122003017", rachunek=MIKRO
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("zatwierdzenie kwartalnej wpłaty VAT"),
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["vat"]
    assert wynik.okres == "2026-09"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_VAT)[0]
    assert wiersz.okres == "2026-09"
    assert wiersz.kwota == Decimal("2540.00")


def test_zatwierdzenie_kwartalnego_vat_bez_okresu_w_tytule_odmawia(cfg, conn):
    """Sam symbol kwartalny okresu nie wymyśla: bez `RRKk` zatwierdzenie
    odmawia (`bank.propozycja_brak_okresu`), jak miesięczny tytuł bez
    `RRM M` — użytkownik podaje okres przy zatwierdzeniu."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-2540.00"), opis="JPK-V7K / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError, match="Okres wpłaty"):
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("kwartalny bez okresu w tytule"),
        )
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    assert wplaty.lista(conn) == []


def test_pozycja_rozdzielona_na_faktury_zakupu_nie_jest_bez_faktury(conn):
    """Przelew -1845,00 zł rozdzielony na dwie faktury zakupu (1230,00 i 615,00 zł) nie jest pozycją bez faktury:
    reguły nie proponują dla niej wpisu, bo przyjęcie propozycji kończyłoby się odmową rozdziału. Opłata bankowa
    z tego samego rachunku dalej jest pozycją bez faktury. Dane fikcyjne: netto i VAT drugiej faktury 500,00 + 115,00 zł."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

    faktura_1 = _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-REG-1", netto="1000.00", vat="230.00")
    faktura_2 = _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-REG-2", netto="500.00", vat="115.00")
    rozdzielona = _dodaj_pozycje(conn, kwota=Decimal("-1845.00"), opis="Przelew za dwie faktury")
    oplata = _dodaj_pozycje(
        conn, kwota=Decimal("-15.00"), opis="Oplata za prowadzenie rachunku", data_waluty="2026-09-06"
    )
    conn.executemany(
        "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze) VALUES (?, ?, ?)",
        [(rozdzielona, faktura_1, 123000), (rozdzielona, faktura_2, 61500)],
    )
    conn.commit()

    ids = [int(w["id"]) for w in bank_reguly._pozycje_bez_faktury(conn, okres=None)]

    assert oplata in ids
    assert rozdzielona not in ids


def test_zatwierdzenie_bez_okresu_w_tytule_odmawia_a_okres_w_pozycji_dziala(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL", rachunek=MIKRO)
    with pytest.raises(BankError, match="Okres wpłaty"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("zatwierdzenie bez okresu")
        )
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    assert wplaty.lista(conn) == []
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("zatwierdzenie z korektą okresu"),
        okres="2026-11",
        rodzaj_wplaty="zaliczka_pit",
    )
    assert len(wynik.wplaty) == 1 and wynik.okres == "2026-11"


def test_zatwierdzenie_prowizji_zapisuje_tylko_klasyfikacje(cfg, conn):
    bank_reguly.wstaw_regule(conn, wzorzec="prowizja bankowa", rodzaj="prowizja", etykieta="")
    pozycja_id = _pozycja(conn, kwota=Decimal("-15.00"), opis="Prowizja bankowa za wrzesień")
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("zatwierdzenie prowizji")
    )
    assert wynik.wplaty == () and wynik.rodzaj == "prowizja"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id)["rodzaj"] == "prowizja"


def test_druga_decyzja_i_zatwierdzenie_dopasowanej_pozycji_sa_odmawiane(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("odrzucenie"))
    with pytest.raises(BankError, match="już rozstrzygniętą propozycję"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("drugi raz")
        )

    dopasowana = _pozycja(conn, kwota=Decimal("-1230.00"), opis="wpłata FV", rachunek=MIKRO)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ? WHERE id = ?",
        (faktura_id, dopasowana),
    )
    with pytest.raises(BankError, match="dopasowana do faktury"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, dopasowana, kontekst=kontekst_testowy("dopasowana")
        )


def test_druga_zatwierdzona_propozycja_nie_wola_zapisu_wplaty(cfg, conn, monkeypatch):
    """Bramka podwójnej decyzji stoi PRZED zapisem wpłaty. Unikalny indeks
    decyzji zwróciłby tę samą odmowę dopiero po zapisie drugiej wpłaty,
    którą transakcja by wycofała — ten test pilnuje, że do zapisu w ogóle
    nie dochodzi."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("pierwsza decyzja")
    )

    wywolania: list[str] = []
    oryginalny_zapis = uslugi_podatki.zapisz_wplate

    def _liczony_zapis(*args: Any, **kwargs: Any) -> Any:
        wywolania.append("zapisz_wplate")
        return oryginalny_zapis(*args, **kwargs)

    monkeypatch.setattr(uslugi_podatki, "zapisz_wplate", _liczony_zapis)
    with pytest.raises(BankError, match="już rozstrzygniętą propozycję"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("druga decyzja")
        )
    assert wywolania == []
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1


def test_zatwierdzenie_nieznanego_id_i_bez_propozycji_odmawia(cfg, conn):
    with pytest.raises(BankError, match="Brak pozycji"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, 99999, kontekst=kontekst_testowy("nieznane id")
        )
    obca = _pozycja(conn, kwota=Decimal("-100.00"), opis="obca pozycja", rachunek="90101010123456789012345678")
    with pytest.raises(BankError, match="nie ma propozycji"):
        uslugi_bank.zatwierdz_propozycje(cfg, conn, obca, kontekst=kontekst_testowy("bez cechy"))
    with pytest.raises(BankError, match="Brak pozycji"):
        uslugi_bank.odrzuc_propozycje(cfg, conn, 99999, kontekst=kontekst_testowy("nieznane id"))


def test_zus_bez_podzialu_odmawia_i_nie_zapisuje_nic(cfg, conn):
    """Przelew na ZUS może obejmować również składki społeczne,
    więc jego cała kwota nie jest składką zdrowotną. Bez podziału na rodzaje program odmawia."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="Podaj, z jakich składek") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna bez kwoty"),
            okres="2026-11",
        )
    assert wyjatek.value.kod == "bank.propozycja_brak_podzialu"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_zus_kwota_inna_niz_przelew_odmawia_i_nie_zapisuje_nic(cfg, conn):
    """Wpłata obejmuje cały przelew 314,96 zł. Kwota 200,00 zł zostawiłaby 114,96 zł bez wpłaty, więc odmowa."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="różni się od przelewu") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna za mała"),
            okres="2026-11",
            podzial={"skladka_zdrowotna": "200,00"},
        )
    assert wyjatek.value.kod == "bank.propozycja_kwota_skladki"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_zus_kwota_rownej_przelewowi_daje_wplate_skladki_zdrowotnej(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("zatwierdzenie zdrowotnej"),
        okres="2026-11",
        podzial={"skladka_zdrowotna": "314,96"},
    )
    assert wynik.rodzaj == "zus" and [w.rodzaj for w in wynik.wplaty] == ["skladka_zdrowotna"]
    assert wynik.okres == "2026-11"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)[0]
    assert wiersz.kwota == Decimal("314.96")


def test_przelew_zus_bez_podzialu_nie_zgaduje_skladki_zdrowotnej(cfg, conn):
    """Przed poprawką brak rodzaju dawał domyślnie składkę zdrowotną i zapisywał wpłatę 314,96 zł. Teraz odmowa."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="Podaj, z jakich składek") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("zus bez podziału"), okres="2026-11"
        )
    assert wyjatek.value.kod == "bank.propozycja_brak_podzialu"
    assert wplaty.lista(conn) == []


def test_przelew_zus_w_spolce_nie_zapisuje_skladki_zdrowotnej(cfg_spolki, conn):
    """Spółka nie płaci składki zdrowotnej przedsiębiorcy. Na rachunek składkowy idzie w niej wyłącznie DRA.
    Przed poprawką zatwierdzenie zapisywało wpłatę 314,96 zł zdrowotnej, której spółka nie płaci."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="skladki_zus_platnika") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg_spolki,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna w spółce"),
            okres="2026-11",
            podzial={"skladka_zdrowotna": "314,96"},
        )
    assert wyjatek.value.kod == "bank.propozycja_rodzaj_wplaty"
    assert wplaty.lista(conn) == []


def test_skladki_spoleczne_wlasciciela_wymagaja_kwoty_calego_przelewu(cfg, conn):
    """Przelew 1000,00 zł na rachunek składkowy z rodzajem składek społecznych właściciela. Kwota 600,00 zł
    zostawiałaby 400,00 zł bez wpłaty, więc odmowa. Przy 1000,00 zł wpłata ma 1000,00 zł tego rodzaju."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1000.00"), opis="ZUS składki społeczne 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="różni się od przelewu"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("społeczne za mała"), okres="2026-11",
            podzial={"skladki_spoleczne_wlasciciela": "600,00"},
        )
    assert wplaty.lista(conn) == []
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("społeczne całość"), okres="2026-11",
        podzial={"skladki_spoleczne_wlasciciela": "1000,00"},
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["skladki_spoleczne_wlasciciela"]
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)[0]
    assert wiersz.kwota == Decimal("1000.00")


def test_pit4_na_mikrorachunku_zapisuje_zaliczke_pit4(cfg, conn):
    """JDG z pracownikiem: przelew PIT-4R 1073,00 zł na mikrorachunek to zaliczka PIT-4 płatnika, nie zaliczka
    właściciela. Przed poprawką rodzaj spoza czterech odmawiał."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PIT-4R 26M11 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("pit4"), okres="2026-11", rodzaj_wplaty="zaliczka_pit4",
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["zaliczka_pit4"]
    wiersze = wplaty.lista(conn, rodzaj="zaliczka_pit4")
    assert len(wiersze) == 1 and wiersze[0].kwota == Decimal("1073.00")


def test_przelew_dra_idzie_przez_usluge_skladek_platnika(cfg, conn):
    """Składki płatnika (DRA) zapisuje usługa ekranu DRA. Przelew 2000,00 zł na rachunek składkowy za DRA 11.2026
    bez zatwierdzonej listy: wpłata 2000,00 zł tego rodzaju, dowiązana do pozycji wyciągu."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-2000.00"), opis="ZUS DRA 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("DRA"), okres="2026-11",
        podzial={"skladki_zus_platnika": "2000,00"},
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["skladki_zus_platnika"]
    wiersze = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)
    assert len(wiersze) == 1 and wiersze[0].kwota == Decimal("2000.00") and wiersze[0].okres == "2026-11"
    assert [w["wplata_id"] for w in bank_reguly.wplaty_decyzji(conn, pozycja_id)] == [wiersze[0].id]


def test_zdanie_z_wplaty_skladek_platnika_wraca_w_zatwierdzeniu(cfg, conn, monkeypatch):
    """Komunikat zapisu wpłaty składek płatnika (nkup, korekta CIT-8) wraca w `WplataZatwierdzenia.zdanie`, a nie tylko
    jako `wplata_id`. Zdanie podstawiam, bo nkup wymaga pełnej DRA; wpłatę zapisuje prawdziwa usługa."""
    from dataclasses import replace

    from eliczydlo.uslugi import place as uslugi_place

    prawdziwa = uslugi_place.zaplac_skladki_platnika
    zdanie = "Nkup za DRA 2026-11 nie został ujęty: test."
    monkeypatch.setattr(
        uslugi_place, "zaplac_skladki_platnika", lambda *args, **kwargs: replace(prawdziwa(*args, **kwargs), komunikat=zdanie)
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-2000.00"), opis="ZUS DRA 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("DRA ze zdaniem"), okres="2026-11",
        podzial={"skladki_zus_platnika": "2000,00"},
    )
    assert [(w.rodzaj, w.zdanie) for w in wynik.wplaty] == [("skladki_zus_platnika", zdanie)]
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)) == 1


def test_zus_kwota_zdrowotnej_wieksza_od_przelewu_odmawia(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError):
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna wieksza"),
            okres="2026-11",
            podzial={"skladka_zdrowotna": "314,97"},
        )
    with pytest.raises(BankError) as zerowa:
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna zero"),
            okres="2026-11",
            podzial={"skladka_zdrowotna": "0,00"},
        )
    assert zerowa.value.kod == "bank.propozycja_kwota_skladki"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_zus_bez_okresu_odmawia_nawet_z_kwota_zdrowotnej(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07")
    with pytest.raises(BankError, match="Okres wpłaty"):
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=kontekst_testowy("zdrowotna bez okresu"),
            podzial={"skladka_zdrowotna": "314,96"},
        )
    assert wplaty.lista(conn) == []


def test_podzial_skladek_dla_podatku_odmawia(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError, match="wyłącznie przelewu na rachunek") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("podatek z podziałem"), podzial={"skladka_zdrowotna": "100,00"}
        )
    assert wyjatek.value.kod == "bank.podzial_niepotrzebny"
    assert wplaty.lista(conn) == []


def test_prowizja_z_okresem_lub_kwota_odmawia_i_zapisuje_tylko_klasyfikacje(cfg, conn):
    bank_reguly.wstaw_regule(conn, wzorzec="prowizja bankowa", rodzaj="prowizja", etykieta="")
    pozycja_id = _pozycja(conn, kwota=Decimal("-15.00"), opis="Prowizja bankowa za wrzesień")
    with pytest.raises(BankError, match="Prowizja bankowa nie tworzy wpłaty"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=kontekst_testowy("prowizja z okresem"), okres="2026-09"
        )
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("prowizja czysta")
    )
    assert wynik.wplaty == () and wplaty.lista(conn) == []


def test_odrzucenie_zdejmuje_pozycje_z_listy_i_zostawia_slad_w_dzienniku(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    assert len(bank_reguly.propozycje(cfg, conn)) == 1
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("odrzucenie"))
    assert bank_reguly.propozycje(cfg, conn) == ()
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'bank_propozycja_odrzucona'"
    ).fetchall()
    assert len(wpisy) == 1


def test_reczna_wplata_tego_samego_przelewu_zostaje_dowiazana_bez_duplikatu(cfg, conn):
    """Wpłata wpisana ręcznie za ten sam przelew nie może dać drugiej
    wpłaty. Zatwierdzenie dowiązuje istniejącą (`wyciag_pozycja_id`, pewność `pewne`)."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 7),
        okres="2026-11",
        kwota=Decimal("1073.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("dowiązanie ręczne")
    )
    assert [(w.wplata_id, w.dowiazana) for w in wynik.wplaty] == [(reczna, True)]
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1
    wiersz = conn.execute("SELECT wyciag_pozycja_id, pewnosc_uzgodnienia FROM wplata WHERE id = ?", (reczna,)).fetchone()
    assert wiersz[0] == pozycja_id
    assert wiersz[1] == "pewne"


def test_reczna_wplata_z_inna_data_odmawia_zamiast_duplikatu(cfg, conn):
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 20),
        okres="2026-11",
        kwota=Decimal("1073.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("wplata z inna data"))
    assert wyjatek.value.kod == "bank.wplata_bliska"
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1
    assert conn.execute("SELECT wyciag_pozycja_id FROM wplata WHERE id = ?", (reczna,)).fetchone()[0] is None
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_dwie_identyczne_reczne_wplaty_sa_niejednoznaczne(cfg, conn):
    for _ in range(2):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            data_wplaty=date(2026, 11, 7),
            okres="2026-11",
            kwota=Decimal("1073.00"),
        )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("dwie reczne"))
    assert wyjatek.value.kod == "bank.wplata_niejednoznaczna"
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_symbole_innych_formularzy_nie_daja_zaliczki(cfg, conn):
    """PIT-4R i CIT 6R to inne formularze, DRA i goły VAT nic nie wnoszą.
    Pauza Unicode w symbolu (PIT—36L) to ten sam symbol co PIT-36L, czyli zeznanie roczne bez rodzaju wpłaty."""
    assert bank_reguly._z_tytulu("PIT-4R 26M11", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("PIT 4R 26M11", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("CIT 6R 26M11", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("DRA 26M11", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("VAT 26M11", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("PIT\u201436L 26M11", podatek=True)[:2] == (None, "2026-11")


def test_pozycja_z_decyzja_znika_z_listy_nierozliczonych(cfg, conn):
    """Pozycja z decyzją nie zostaje na liście nierozliczonych kroku Bank."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    assert len(uslugi_bank.nierozliczone_pozycje(conn, "2026-11")) == 1
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("odrzucenie listy"))
    assert uslugi_bank.nierozliczone_pozycje(conn, "2026-11") == ()


def test_odrzucenie_pozycji_bez_propozycji_odmawia(cfg, conn):
    """`odrzuc_propozycje` przyjmuje tylko pozycję z propozycją."""
    obca = _pozycja(conn, kwota=Decimal("-100.00"), opis="obca pozycja", rachunek="90101010123456789012345678")
    with pytest.raises(BankError, match="nie ma propozycji wpisu do odrzucenia") as wyjatek:
        uslugi_bank.odrzuc_propozycje(cfg, conn, obca, kontekst=kontekst_testowy("odrzucenie obcej"))
    assert wyjatek.value.kod == "bank.brak_propozycji"
    assert bank_reguly.decyzja_pozycji(conn, obca) is None


def test_nieprawidlowy_nip_firmy_nie_przerywa_rozpoznania(conn):
    """NIP firmy, z którego nie da się wyliczyć mikrorachunku, to brak cechy
    (bez wyjątku), a nie AttributeError z nieistniejącego `NieprawidlowyNipError`."""
    cfg_zly = Konfiguracja(
        katalog_glowny=Path("/tmp"),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "123", "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()
    assert bank_reguly.zbadaj(cfg_zly, wiersz, bank_reguly.reguly(conn)) is None


# --- odmowa salda przy imporcie (decyzja 5, uwaga 6) ---

_WYCIAG_ZLE_SALDO = """:20:STMT0001
:25:PL61109010140000071219812874
:60F:C260901PLN10000,00
:61:2609020902C1230,00NTRFFV20261//12345
:86:Zaplata za FV/2026/1 od Kontrahent Sp. z o.o.
:61:2609030903D500,00NTRFCZYNSZ//67890
:86:Czynsz za biuro wrzesien
:62F:C260930PLN99999,00
-
"""


def test_import_mt940_z_niezgodnym_saldem_nie_zapisuje_nic(cfg, conn, tmp_path):
    """Skutek odmowy: plik z saldem zamknięcia niezgodnym z pozycjami nie zostawia
    żadnego wiersza wyciągu, pozycji ani wpisu w dzienniku."""
    plik = tmp_path / "zly.sta"
    plik.write_text(_WYCIAG_ZLE_SALDO, encoding="utf-8")
    dziennik_przed = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError, match="Saldo zamknięcia") as wyjatek:
        uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, plik, kontekst=kontekst_testowy("import zlego salda"))
    assert wyjatek.value.kod == "bank.mt940_saldo"
    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0] == dziennik_przed


def test_wyciag_bez_pozycji_z_niezgodnym_saldem_jest_odrzucany(cfg, conn, tmp_path):
    """Wyciąg bez żadnej pozycji też sprawdza zgodność sald. Pusta lista pozycji
    nie jest pominięciem kontroli: plik z saldem zamknięcia innym niż otwarcie odrzuca się w całości."""
    plik = tmp_path / "pusty.sta"
    plik.write_text(
        ":20:STMT0002\n:25:PL61109010140000071219812874\n"
        ":60F:C260901PLN10000,00\n:62F:C260930PLN99999,00\n-\n",
        encoding="utf-8",
    )
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        uslugi_bank.importuj_mt940_i_eksportuj(cfg, conn, plik, kontekst=kontekst_testowy("pusty wyciąg"))
    assert wyjatek.value.kod == "bank.mt940_saldo"
    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 0


# --- uwagi o bliskim dopasowaniu, cofnięcie decyzji i wpłaty dowiązane ---


def _wiersz(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()


def _kontekst(opis: str):
    return kontekst_testowy(opis)


def test_tytul_goly_cit_i_pit_bez_okresu_nie_daje_rodzaju_wplaty():
    """CIT bez formularza to płatność z decyzji, nie zaliczka. Goly `PIT` bez
    okresu też nie daje rodzaju; `PIT` z okresem miesięcznym to zaliczka przy skali (test niżej)."""
    assert bank_reguly._z_tytulu("CIT 26M11", podatek=True)[:2] == ("zaliczka_cit", "2026-11")
    for tytul in ("CIT", "PIT"):
        assert bank_reguly._z_tytulu(tytul, podatek=True)[0] is None, tytul
    assert bank_reguly._z_tytulu("PIT-36L 26M11", podatek=True)[:2] == (None, "2026-11")


def test_tytul_pit_skali_z_okresem_miesiecznym_daje_zaliczke_pit():
    """Zaliczka przy skali idzie w kodzie QR pod symbolem `PIT` (wykaz, cz. II Lp. 1), tak jak
    `PPL` przy liniowym. Wcześniej ten tytuł był płatnością z decyzji, więc przelew z kodu
    QR skali nie dopasowywał się do zaliczki. Zmiana tego testu jest zamierzona: symbol
    `PIT` z okresem RRMM to teraz zaliczka, a goly `PIT` bez okresu nadal nie."""
    assert bank_reguly._z_tytulu("PIT 26M11", podatek=True) == (
        "zaliczka_pit",
        "2026-11",
        "z tytułu odczytano rodzaj wpłaty „zaliczka_pit”; okres 2026-11",
    )
    assert bank_reguly._z_tytulu("PIT 26M11 / NIP 1122003017", podatek=True)[0] == "zaliczka_pit"
    assert bank_reguly._z_tytulu("PIT 26R", podatek=True)[0] is None


def test_cit8_i_pit36l_to_zeznania_nie_daja_rodzaju_wplaty():
    """Wykaz MF: CIT-8 (cz. I, Lp. 4) i PIT-36L (cz. II, Lp. 8) to zeznania. Dopłata z zeznania nie jest zaliczką,
    więc tytuł z tym symbolem nie daje rodzaju, także gdy ma okres roczny `26R` albo brak okresu."""
    assert bank_reguly._z_tytulu("CIT-8 za 2026", podatek=True)[:2] == (None, None)
    assert bank_reguly._z_tytulu("CIT 8 za 2026", podatek=True)[:2] == (None, None)
    assert bank_reguly._z_tytulu("CIT-8 26R", podatek=True)[:2] == (None, None)
    assert bank_reguly._z_tytulu("PIT-36L 26R", podatek=True)[:2] == (None, None)


def test_tytul_zlozony_przez_program_wraca_z_tym_samym_rodzajem_i_okresem():
    """Tytuły, które program składa na mikrorachunek (`podatki.mikrorachunek.tytul_przelewu`), rozpoznanie
    czyta z tym samym rodzajem i okresem. Oczekiwane wartości z ręcznego rozpisania: miesiąc 11 albo 8 roku 2026,
    kwartał 3 (wrzesień 2026)."""
    from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek

    nip = "1122003017"
    przypadki = (
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_ZALICZKA_CIT, rok=2026, miesiac=11, nip=nip), ("zaliczka_cit", "2026-11")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_ZALICZKA_PIT_SKALA, rok=2026, miesiac=11, nip=nip), ("zaliczka_pit", "2026-11")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_ZALICZKA_PIT_LINIOWY, rok=2026, miesiac=11, nip=nip), ("zaliczka_pit", "2026-11")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU, rok=2026, miesiac=8, nip=nip), ("zaliczka_ryczaltu", "2026-08")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU, rok=2026, kwartal=3, nip=nip), ("zaliczka_ryczaltu", "2026-09")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_VAT_KWARTALNY, rok=2026, kwartal=3, nip=nip), ("vat", "2026-09")),
        (podatki_mikrorachunek.tytul_przelewu(podatki_mikrorachunek.SYMBOL_VAT_MIESIECZNY, rok=2026, miesiac=11, nip=nip), ("vat", "2026-11")),
    )
    for tytul, oczekiwane in przypadki:
        assert bank_reguly._z_tytulu(tytul, podatek=True)[:2] == oczekiwane, tytul


def test_goly_pit_skali_na_mikrorachunku_daje_zaliczke_pit(cfg, conn):
    """Tytuł z kodu QR zaliczki przy skali (`PIT 26M11 / NIP ...`) na mikrorachunku daje
    propozycję podatku z rodzajem `zaliczka_pit` i okresem z tytułu."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-1073.00"), opis="PIT 26M11 / NIP 1122003017", rachunek=MIKRO
    )
    propozycja = bank_reguly.zbadaj(cfg, _wiersz(conn, pozycja_id), bank_reguly.reguly(conn))
    assert propozycja is not None and propozycja.rodzaj == "podatek"
    assert propozycja.rodzaj_wplaty == "zaliczka_pit"
    assert propozycja.okres == "2026-11"


def test_tytul_z_okresem_rocznym_nie_daje_rodzaju_a_kwartalny_nie_jest_miesieczny():
    """Dopłata roczna albo kwartalna nie jest zaliczką miesięczną. Zaliczka CIT za I kwartał
    idzie w ewidencji na marzec (1 × 3), a nie na miesiąc zgadnięty z numeru kwartału."""
    assert bank_reguly._z_tytulu("PIT-36L 26R", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("CIT-8 26R", podatek=True)[0] is None
    assert bank_reguly._z_tytulu("CIT 26K1", podatek=True)[:2] == ("zaliczka_cit", "2026-03")
    assert bank_reguly._z_tytulu("PIT-36L 26M11", podatek=True)[:2] == (None, "2026-11")


def test_plik_mt940_z_mikrorachunkiem_w_polu_86_daje_propozycje(cfg, conn):
    """Ścieżka od pliku do propozycji. Parser czyta pole :86: z `~38`
    przyklejonym do `PL`, pozycja trafia do bazy i `zbadaj` daje propozycję podatku.
    Plik jest syntetyczny; realnego formatu banku nadal nie sprawdzono."""
    plik = PRZYKLAD_PROSTY.replace("Czynsz za biuro wrzesien", f"PPL 26M11 ~38{MIKRO}")
    wyciagi = mt940.parsuj_wyciagi(plik, "test.sta")
    # Tak jak import: najpierw pozycje, potem wyciągi wiążące pozycje po hashu.
    bank_model.importuj(conn, [p for w in wyciagi for p in w.pozycje])
    bank_model.zapisz_wyciagi(conn, wyciagi)
    pozycja_id = conn.execute("SELECT id FROM wyciag_pozycja WHERE opis LIKE '%~38%'").fetchone()[0]
    propozycja = bank_reguly.zbadaj(cfg, _wiersz(conn, pozycja_id), bank_reguly.reguly(conn))
    assert propozycja is not None and propozycja.rodzaj == "podatek"
    assert "mikrorachunkiem" in propozycja.uzasadnienie


def test_rachunek_z_przyklejonym_pl_po_podpolu_86_rozpoznany(cfg, conn):
    """W `:86:` podpole `~38` przykleja się do `PL`, `~38PL61…`. Granica
    cyfr przed `PL` odrzucała taką pozycję, więc propozycji nie było."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis=f"PPL 26M11 ~38{MIKRO}")
    propozycja = bank_reguly.zbadaj(cfg, _wiersz(conn, pozycja_id), bank_reguly.reguly(conn))
    assert propozycja is not None and propozycja.rodzaj == "podatek"
    assert "mikrorachunkiem" in propozycja.uzasadnienie


def test_reczna_skladka_innego_okresu_przy_zgodnej_kwocie_i_dacie_odmawia(cfg, conn):
    """Składka wpisana ręcznie za ten przelew z innym okresem to
    odmowa `bank.wplata_bliska`, a nie druga składka zdrowotna."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 12, 7),
        okres="2026-10",
        kwota=Decimal("200.00"),
    )
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-200.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg,
            conn,
            pozycja_id,
            kontekst=_kontekst("składka inny okres"),
            okres="2026-11",
            podzial={"skladka_zdrowotna": "200,00"},
        )
    assert wyjatek.value.kod == "bank.wplata_bliska"
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)] == [reczna]
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_reczna_wplata_innego_okresu_przy_zgodnej_kwocie_i_dacie_odmawia(cfg, conn):
    """Okres nie jest kluczem dowiązania. Wpłata o tej samej kwocie i dacie
    z innym okresem to odmowa `bank.wplata_bliska`, a nie druga wpłata."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 7),
        okres="2026-10",
        kwota=Decimal("1073.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("inny okres"))
    assert wyjatek.value.kod == "bank.wplata_bliska"
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)] == [reczna]
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_ta_sama_data_i_okres_przy_innej_kwocie_odmawia_bliskosci(cfg, conn):
    """Ten sam okres i ta sama data przy innej kwocie to wpłata bliska (odmowa), a nie druga wpłata."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 7),
        okres="2026-11",
        kwota=Decimal("1000.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("inna kwota, ten sam okres"))
    assert wyjatek.value.kod == "bank.wplata_bliska"
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)] == [reczna]
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_reczna_skladka_zdrowotna_tego_samego_przelewu_zostaje_dowiazana(cfg, conn):
    """Składka wpisana ręcznie za ten przelew zostaje dowiązana."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 12, 7),
        okres="2026-11",
        kwota=Decimal("200.00"),
    )
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-200.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("zus dowiazanie"), okres="2026-11",
        podzial={"skladka_zdrowotna": "200,00"},
    )
    assert [(w.wplata_id, w.dowiazana) for w in wynik.wplaty] == [(reczna, True)]
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)] == [reczna]


def test_zus_kwota_zdrowotnej_rowna_przelewowi_jest_dozwolona(cfg, conn):
    """Granica (uwaga 11): składka zdrowotna równa całemu przelewowi przechodzi,
    o grosz więcej odmawia."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=_kontekst("o grosz za dużo"), okres="2026-11",
            podzial={"skladka_zdrowotna": "314,97"},
        )
    assert wyjatek.value.kod == "bank.propozycja_kwota_skladki"
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA) == []
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("granica"), okres="2026-11",
        podzial={"skladka_zdrowotna": "314,96"},
    )
    assert len(wynik.wplaty) == 1
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)[0].kwota == Decimal("314.96")


def test_stala_skladka_zdrowotna_w_trzech_miesiacach_daje_trzy_wplaty(cfg, conn):
    """Składka zdrowotna jest stała co miesiąc. Wpłaty wpisane ręcznie za poprzednie miesiące
    (niepowiązane z wyciągiem) mają tę samą kwotę, ale inne daty i okresy, więc nie są bliskie
    przelewowi za kolejny miesiąc. Zatwierdzone wpłaty są dowiązane do pozycji, więc tej sytuacji nie
    odtwarzają (test ma działać na wpłatach ręcznych)."""
    for okres, data in (("2026-09", date(2026, 10, 7)), ("2026-10", date(2026, 11, 7))):
        wplaty.zapisz(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=data, okres=okres, kwota=Decimal("200.00")
        )
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-200.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("zdrowotna listopad"), okres="2026-11",
        podzial={"skladka_zdrowotna": "200,00"},
    )
    assert len(wynik.wplaty) == 1 and wynik.okres == "2026-11" and wynik.wplaty[0].dowiazana is False
    wiersze = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert sorted(w.okres for w in wiersze) == ["2026-09", "2026-10", "2026-11"]
    assert all(w.kwota == Decimal("200.00") for w in wiersze)


def test_dowiazanie_odmawia_nieprawidlowej_daty_z_formularza(cfg, conn):
    """Data z formularza przechodzi walidację przed dowiązaniem, nie dopiero w zapisie."""
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 7),
        okres="2026-11",
        kwota=Decimal("1073.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(NieprawidloweDaneError, match="nie jest poprawną datą"):
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=_kontekst("data 13. miesiąca"), data_wplaty="2026-13-45"
        )
    assert conn.execute("SELECT wyciag_pozycja_id FROM wplata WHERE id = ?", (reczna,)).fetchone()[0] is None
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_zatwierdzona_prowizja_nie_daje_problemu_kroku_bank(cfg, conn):
    """Zatwierdzona prowizja to klasyfikacja, a nie robota do wykonania. Problem bez obejścia trzymałby
    status kroku Bank „Wymaga uwagi” na stałe, więc go nie ma. Ślad zostaje w rozstrzygniętych
    propozycjach jako rodzaj „prowizja”."""
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    bank_reguly.wstaw_regule(conn, wzorzec="prowizja bankowa", rodzaj="prowizja", etykieta="")
    pozycja_id = _pozycja(conn, kwota=Decimal("-15.00"), opis="Prowizja bankowa za listopad")
    uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("prowizja do kroku Bank"))
    assert uslugi_bank.nierozliczone_pozycje(conn, "2026-11") == ()
    assert uslugi_rozliczenie._problemy_bank(conn, "2026-11") == []
    assert [d.rodzaj for d in uslugi_bank.decyzje_propozycji(conn, okres="2026-11")] == ["prowizja"]


def test_zatwierdz_dopasowanie_pozycji_z_decyzja_odmawia(cfg, conn):
    """Pozycja z decyzją o propozycji nie przyjmuje dopasowania do faktury."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("odrzucenie przed dopasowaniem"))
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_dopasowanie(
            cfg, conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz", kontekst=_kontekst("dopasowanie po odrzuceniu")
        )
    assert wyjatek.value.kod == "bank.propozycja_rozstrzygnieta"


# --- cofnięcie decyzji ---


def test_cofniecie_usuwa_wplate_utworzona_i_ponowne_zatwierdzenie_nie_dubluje(cfg, conn):
    """Zatwierdzenie przelewu 200,00 zdrowotnej, cofnięcie, ponowne zatwierdzenie tego samego przelewu. W ewidencji
    zostaje jedna wpłata 200,00, a nie dwie: po cofnięciu wpłata znika, więc drugie zatwierdzenie jej nie dowiązuje."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-200.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    pierwsze = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("zdrowotna 200"), okres="2026-11",
        podzial={"skladka_zdrowotna": "200,00"},
    )
    assert len(pierwsze.wplaty) == 1 and pierwsze.wplaty[0].dowiazana is False
    uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("cofnięcie 200"))
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA) == []
    # Konsument odliczenia, nie lista wpłat (uwaga 5a): po cofnięciu suma składki za rok wynosi zero.
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-11"
    ) == Decimal("0")
    assert _liczba_wpisow(conn, "wplata_usunieta") == 1
    assert _liczba_wpisow(conn, "bank_propozycja_cofnieta") == 1
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    assert [p.pozycja_id for p in uslugi_bank.nierozliczone_pozycje(conn, "2026-12")] == [pozycja_id]
    ponowne = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("zdrowotna 200 ponownie"), okres="2026-11",
        podzial={"skladka_zdrowotna": "200,00"},
    )
    wiersze = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert len(wiersze) == 1
    assert wiersze[0].kwota == Decimal("200.00")
    assert [w.wplata_id for w in ponowne.wplaty] == [wiersze[0].id]
    # Wpłata ma datę wpłaty z dnia waluty pozycji, więc mieści się w sumie do grudnia, nie do listopada.
    assert wplaty.suma_zaplacona_do_miesiaca(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=2026, do_miesiaca="2026-12"
    ) == Decimal("200.00")


def _liczba_wpisow(conn: sqlite3.Connection, operacja: str) -> int:
    return conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]


def test_cofniecie_dowiazanej_wplaty_recznej_zostawia_wplate_i_odpina_ja(cfg, conn):
    reczna = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 11, 7),
        okres="2026-11",
        kwota=Decimal("1073.00"),
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("dowiązanie"))
    assert wynik.wplaty[0].dowiazana is True
    uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("cofnięcie dowiązania"))
    wiersz = conn.execute("SELECT wyciag_pozycja_id, pewnosc_uzgodnienia FROM wplata WHERE id = ?", (reczna,)).fetchone()
    assert wiersz is not None
    assert tuple(wiersz) == (None, None)
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    # Pozycja wraca do nierozliczonych, a odpięcie trafia do dziennika.
    assert [p.pozycja_id for p in uslugi_bank.nierozliczone_pozycje(conn, "2026-11")] == [pozycja_id]
    assert _liczba_wpisow(conn, "wplata_odpieta_od_wyciagu") == 1


def test_wplata_z_decyzja_nie_da_sie_usunac_zwyklym_usunieciem(cfg, conn):
    """`podatki wplata usun` na wpłacie wskazanej przez decyzję odmawia z wyjściem
    o kodzie, który kieruje do cofnięcia, zamiast wyjścia z SQLite o kluczu obcym."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    pozycja_id = _pozycja(
        conn, kwota=Decimal("-200.00"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=_kontekst("zdrowotna do usunięcia"), okres="2026-11",
        podzial={"skladka_zdrowotna": "200,00"},
    )
    wplata_id = wynik.wplaty[0].wplata_id
    with pytest.raises(NieprawidloweDaneError, match="cofnij") as wyjatek:
        uslugi_podatki.usun_wplate(cfg, conn, wplata_id, kontekst=_kontekst("usunięcie wpłaty z decyzją"))
    assert wyjatek.value.kod == "podatki.wplata_z_decyzji_bankowej"
    assert [w.id for w in wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)] == [wplata_id]
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is not None


# --- bramka usunięcia wpłaty: złożone zeznanie i potwierdzenie ---


def _zloz(conn: sqlite3.Connection, *, kanal: str, rodzaj: str, okres: str, status: str = "przyjete") -> None:
    from eliczydlo.zlozenia import model as zlozenia_model

    zlozenia_model.zapisz(
        conn, kanal=kanal, rodzaj=rodzaj, zlozono="2027-04-20", status=status, zrodlo="recznie", okres=okres
    )


def _usun(cfg: Konfiguracja, conn: sqlite3.Connection, wplata_id: int) -> None:
    from eliczydlo.uslugi import podatki as uslugi_podatki

    uslugi_podatki.usun_wplate(cfg, conn, wplata_id, kontekst=_kontekst("usunięcie wpłaty"))


def _zapisz(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rodzaj: str, data_tekst: str, okres: str, kwota_tekst: str
) -> int:
    """Zapis przez tę samą usługę co `podatki wplata dodaj` i zatwierdzenie propozycji: tylko tu jest bramka zapisu."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    return uslugi_podatki.zapisz_wplate(
        cfg, conn, kontekst=_kontekst("zapis wpłaty"), rodzaj=rodzaj, data_tekst=data_tekst, okres=okres, kwota_tekst=kwota_tekst
    )


def _id_wplat(conn: sqlite3.Connection, rodzaj: str) -> list[int]:
    return [w.id for w in wplaty.lista(conn, rodzaj=rodzaj)]


def test_usuniecie_zaliczki_przed_zlozeniem_dziala_po_zlozeniu_odmawia(cfg, conn):
    """HIGH 2: wpłata zaliczki za rok z złożonym PIT-36L nie znika. Przed złożeniem usunięcie
    działa, po złożeniu odmawia i wpłata zostaje w rejestrze."""
    przed = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 10, 7), okres="2026-10", kwota=Decimal("1073.00")
    )
    po = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    _usun(cfg, conn, przed)
    assert przed not in _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT)

    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        _usun(cfg, conn, po)
    assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert po in _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT)


def test_cofniecie_zatwierdzonej_zaliczki_po_zlozeniu_odmawia_i_zostawia_decyzje(cfg, conn):
    """HIGH 2, ścieżka cofnięcia: przed złożeniem cofnięcie działa. Po złożeniu PIT-36L odmowa, a
    decyzja i wpłata zostają (odmowa wewnątrz transakcji cofa też kasowanie decyzji)."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    pierwsze = uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("przed złożeniem"))
    assert len(pierwsze.wplaty) == 1
    uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("cofnięcie przed złożeniem"))
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT) == []

    ponowne = uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("ponowne zatwierdzenie"))
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("cofnięcie po złożeniu"))
    assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is not None
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT) == [ponowne.wplaty[0].wplata_id]


def test_cofniecie_dowiazanej_wplaty_po_zlozeniu_dziala_bo_wplata_zostaje(cfg, conn):
    """Odpinanie nie zmienia sum wpłat (wpłata zostaje z tą samą kwotą, okresem i datą),
    więc bramka go nie blokuje. Decyzja dla dowiązanej wpłaty: wpłata zostaje, pozycja wraca."""
    reczna = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    dowiazanie = uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("dowiązanie"))
    assert [(w.wplata_id, w.dowiazana) for w in dowiazanie.wplaty] == [(reczna, True)]
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026")
    uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("odpięcie po złożeniu"))
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT) == [reczna]
    assert conn.execute("SELECT wyciag_pozycja_id FROM wplata WHERE id = ?", (reczna,)).fetchone()[0] is None


def test_skladka_zdrowotna_liczy_sie_w_roku_daty_wplaty_nie_okresu(cfg, conn):
    """P1 (doradca): składka odlicza się kasowo w roku daty wpłaty. Składka za 2026-12 zapłacona
    2027-01-15 nie należy do zeznania za 2026, tylko za 2027."""
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026")
    w_2027 = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2027, 1, 15), okres="2026-12", kwota=Decimal("200.00")
    )
    _usun(cfg, conn, w_2027)
    assert w_2027 not in _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA)

    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2027")
    po = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2027, 2, 10), okres="2027-01", kwota=Decimal("200.00")
    )
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        _usun(cfg, conn, po)
    assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"


def test_zeznanie_pit36_skalowe_blokuje_zaliczke_i_wymaga_okresu_rocznego(cfg, conn):
    """PIT-36 (forma skalowa) liczy zaliczki jak PIT-36L: jego złożenie blokuje zaliczkę za rok.
    Okres miesięczny przy PIT-36 odmawia, jak przy PIT-36L."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36", okres="2026-11")
    assert odmowa.value.kod == "zlozenia.zle_dane"
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        _usun(cfg, conn, wplata_id)
    assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"


def test_zlozenie_odrzucone_nie_blokuje_usuniecia(cfg, conn):
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026", status="odrzucone")
    _usun(cfg, conn, wplata_id)
    assert wplata_id not in _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT)


def test_zamkniety_miesiac_nie_blokuje_usuniecia_ani_zapisu_wplaty(cfg, conn):
    """Wpłata jest zdarzeniem kasowym, a nie zapisem księgi. Zamknięcie miesiąca KPiR, zarówno
    okresu, jak i miesiąca daty wpłaty, nie blokuje usunięcia ani zapisu, dopóki nie ma złożonego zeznania."""
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-11'), ('2026-12')")
    vat = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_VAT, data_wplaty=date(2026, 12, 20), okres="2026-11", kwota=Decimal("500.00")
    )
    _usun(cfg, conn, vat)
    assert vat not in _id_wplat(conn, wplaty.RODZAJ_VAT)
    skladka = _zapisz(
        cfg, conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_tekst="2026-12-07", okres="2026-11", kwota_tekst="200,00"
    )
    _usun(cfg, conn, skladka)
    assert skladka not in _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA)


def test_zapis_skladki_do_zlozonego_pit36l_odmawia_a_rok_nastepny_dziala(cfg, conn):
    """Zapis jest symetryczny z usunięciem: wpłata wchodząca do złożonego zeznania nie powstaje.
    Składka zapłacona w stycznii następnego roku wchodzi do zeznania tego roku."""
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36L", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as wyjatek:
        _zapisz(
            cfg, conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_tekst="2026-05-10", okres="2026-04", kwota_tekst="200,00"
        )
    assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-36L za 2026" in str(wyjatek.value)
    assert _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA) == []
    w_2027 = _zapisz(
        cfg, conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_tekst="2027-01-15", okres="2026-12", kwota_tekst="200,00"
    )
    assert _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA) == [w_2027]


def test_zeznanie_pit28_blokuje_zaliczke_pit_przy_usunieciu_i_zapisie(cfg, conn):
    """PIT-28 (ryczałt) rozlicza zaliczki PIT per okres, więc jego złożenie blokuje wpłatę za rok
    w obu kierunkach: usunięcie istniejącej i zapis nowej."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-28", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as usuniecie:
        _usun(cfg, conn, wplata_id)
    assert usuniecie.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-28 za 2026" in str(usuniecie.value)
    with pytest.raises(NieprawidloweDaneError) as zapis:
        _zapisz(cfg, conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_tekst="2026-12-07", okres="2026-12", kwota_tekst="1073,00")
    assert zapis.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT) == [wplata_id]


def test_pit28_blokuje_usuniecie_i_zapis_zaliczki_ryczaltu(cfg, conn):
    """Zaliczka ryczałtu za 2026-12 wchodzi kwotą do PIT-28 (poz. 236), więc po złożeniu PIT-28 nie da się jej
    usunąć ani dopisać za ten sam rok. Bez gałęzi rodzaju ryczałtu odmowa nie padała i rejestr rozjeżdżał się z zeznaniem."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU, data_wplaty=date(2027, 1, 20), okres="2026-12", kwota=Decimal("1000.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-28", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as usuniecie:
        _usun(cfg, conn, wplata_id)
    assert usuniecie.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-28 za 2026" in str(usuniecie.value)
    with pytest.raises(NieprawidloweDaneError) as zapis:
        _zapisz(cfg, conn, rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU, data_tekst="2027-01-20", okres="2026-11", kwota_tekst="1000,00")
    assert zapis.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_RYCZALTU) == [wplata_id]


def test_skladka_przy_zlozonym_pit36_skalowym_da_sie_usunac(cfg, conn):
    """Zeznanie skalowe PIT-36 nie odlicza składki zdrowotnej, więc jego złożenie nie blokuje składki.
    Blokują ją PIT-36L i PIT-28 (ryczałt odlicza połowę składki zdrowotnej, art. 11 ust. 1a ustawy o ryczałcie)."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 3, 10), okres="2026-02", kwota=Decimal("200.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-36", okres="2026")
    _usun(cfg, conn, wplata_id)
    assert wplata_id not in _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA)


def test_skladka_zdrowotna_przy_zlozonym_pit28_odmawia_usuniecia_i_zapisu(cfg, conn):
    """PIT-28 odlicza połowę składki zdrowotnej (art. 11 ust. 1a ustawy o ryczałcie), więc jego złożenie
    blokuje składkę zdrowotną roku w obu kierunkach. Kwota ręczna: 200,00 zł za 2026."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 3, 10), okres="2026-02", kwota=Decimal("200.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-28", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as usuniecie:
        _usun(cfg, conn, wplata_id)
    assert usuniecie.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-28 za 2026" in str(usuniecie.value)
    with pytest.raises(NieprawidloweDaneError) as zapis:
        _zapisz(cfg, conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_tekst="2026-05-10", okres="2026-04", kwota_tekst="200,00")
    assert zapis.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA) == [wplata_id]


def test_skladka_spoleczna_przy_zlozonym_pit28_odmawia_usuniecia_i_zapisu(cfg, conn):
    """Składki społeczne właściciela odlicza PIT-28 (art. 26 ust. 1 pkt 2 ustawy o PIT w związku z art. 11
    ustawy o ryczałcie), więc złożenie PIT-28 blokuje ich usunięcie i zapis za ten rok. Kwota ręczna: 1788,29 zł."""
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, data_wplaty=date(2026, 3, 10), okres="2026-02", kwota=Decimal("1788.29")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-28", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as usuniecie:
        _usun(cfg, conn, wplata_id)
    assert usuniecie.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "PIT-28 za 2026" in str(usuniecie.value)
    with pytest.raises(NieprawidloweDaneError) as zapis:
        _zapisz(cfg, conn, rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA, data_tekst="2026-05-10", okres="2026-04", kwota_tekst="1788,29")
    assert zapis.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert _id_wplat(conn, wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA) == [wplata_id]


def test_pit28_blokuje_usuniecie_skladki_zdrowotnej_i_spolecznej(cfg, conn):
    """PIT-28 odlicza składkę zdrowotną i składki społeczne właściciela kasowo w roku wpłaty, więc jego
    złożenie blokuje usunięcie obu rodzajów wpłat z tego roku (zdrowotna 200,00 zł, społeczne 1000,00 zł)."""
    zdrowotna = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 3, 10), okres="2026-02", kwota=Decimal("200.00")
    )
    spoleczne = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 3, 10),
        okres="2026-02",
        kwota=Decimal("1000.00"),
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="PIT-28", okres="2026")
    for wplata_id in (zdrowotna, spoleczne):
        with pytest.raises(NieprawidloweDaneError) as wyjatek:
            _usun(cfg, conn, wplata_id)
        assert wyjatek.value.kod == "podatki.wplata_zlozone_zeznanie"
        assert "PIT-28 za 2026" in str(wyjatek.value)
    assert zdrowotna in _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA)
    assert spoleczne in _id_wplat(conn, wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA)


def test_sp_cywilna_nie_ma_zaliczki_cit():
    """Spółka cywilna nie jest podatnikiem CIT (art. 1 ustawy o CIT), więc z wyciągu nie zapisze
    zaliczki CIT. Ręcznie: ('vat', 'zaliczka_pit4', 'zaliczka_pit8ar'). Spółka z o.o. zostaje z CIT.

    MUTACJA-DOWOD: powrót do wspólnej listy spółek daje `zaliczka_cit` i czerwieni pierwszy assert."""
    assert bank_reguly.rodzaje_podatku_dla_formy("sp_cywilna") == (
        "vat",
        "zaliczka_pit4",
        "zaliczka_pit8ar",
    )
    assert "zaliczka_cit" in bank_reguly.rodzaje_podatku_dla_formy("sp_zoo")


def test_zaliczka_cit_wchodzi_do_cit8_za_rok_poczatku_okresu_obrotowego(cfg, conn):
    """Zaliczka CIT liczy się per okres do ewidencji CIT-8 za rok początku okresu obrotowego. CIT-8 za
    poprzedni rok nie blokuje zaliczki bieżącego roku."""
    from eliczydlo.ksiegi import model as ksiegi_model

    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    _zloz(conn, kanal="edeklaracje", rodzaj="CIT-8", okres="2025")
    zaliczka = _zapisz(
        cfg, conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, data_tekst="2026-12-05", okres="2026-11", kwota_tekst="500,00"
    )
    _usun(cfg, conn, zaliczka)
    assert zaliczka not in _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_CIT)


def test_zaliczka_cit_do_zlozonego_cit8_odmawia_usuniecia_i_zapisu(cfg, conn):
    from eliczydlo.ksiegi import model as ksiegi_model

    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    zaliczka = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, data_wplaty=date(2026, 12, 5), okres="2026-11", kwota=Decimal("500.00")
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="CIT-8", okres="2026")
    with pytest.raises(NieprawidloweDaneError) as usuniecie:
        _usun(cfg, conn, zaliczka)
    assert usuniecie.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "CIT-8 za 2026" in str(usuniecie.value)
    with pytest.raises(NieprawidloweDaneError) as zapis:
        _zapisz(cfg, conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, data_tekst="2026-12-06", okres="2026-10", kwota_tekst="450,00")
    assert zapis.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_CIT) == [zaliczka]


def test_usuniecie_wplaty_za_miesiac_granicy_sprawdza_zeznanie_jej_okresu(cfg, conn):
    """Bramka usunięcia (`_sprawdz_usuniecie_wplaty`) brała rok z pierwszego dnia miesiąca, a nie okresu
    wskazanego na wpłacie. Okres 2026/2027 kończy się 14.02.2027, a likwidacja zaczyna się 15.02.2027, więc
    luty 2027 dzieli granicę. Wpłata wskazana likwidacji należy do roku 2027 i po złożeniu CIT-8 za 2027
    odmawia usunięcia. Wpłata wskazana okresowi 2026/2027 należy do roku 2026 i usuwa się bez względu na to zeznanie."""
    from eliczydlo.ksiegi import model as ksiegi_model

    # Okres kończy się dniem przed otwarciem likwidacji, więc koniec w połowie miesiąca jest znany (zamknięcie ksiąg).
    przed = ksiegi_model.otworz_okres(
        conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 2, 14), zamkniecie_znane=True
    )
    likwidacja = ksiegi_model.otworz_okres(
        conn, nazwa="likwidacja", data_od=date(2027, 2, 15), data_do=date(2027, 6, 30)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
    wplata_likwidacji = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2027, 2, 20),
        okres="2027-02",
        kwota=Decimal("1000.00"),
        okres_obrotowy_id=likwidacja,
    )
    wplata_przed = wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2027, 2, 21),
        okres="2027-02",
        kwota=Decimal("800.00"),
        okres_obrotowy_id=przed,
    )
    _zloz(conn, kanal="edeklaracje", rodzaj="CIT-8", okres="2027")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _usun(cfg, conn, wplata_likwidacji)
    assert blad.value.kod == "podatki.wplata_zlozone_zeznanie"
    assert "CIT-8 za 2027" in str(blad.value)

    _usun(cfg, conn, wplata_przed)
    assert _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_CIT) == [wplata_likwidacji]


def test_wplata_z_dolaczonym_potwierdzeniem_da_sie_usunac_a_plik_zostaje_w_rejestrze(cfg, conn):
    """Błędną wpłatę z potwierdzeniem przelewu da się usunąć i wpisać od nowa. Potwierdzenie zostaje w rejestrze
    dokumentów bez powiązania (`encja_typ` NULL), gotowe do przypięcia do poprawnej wpłaty. Liczby: wpłata 1073,00 zł
    za 2026-11, bez złożonego zeznania i bez wpisu KPiR, więc nic innego jej nie blokuje."""
    from eliczydlo.dokumenty import model as dokumenty_model
    from eliczydlo.uslugi import podatki as uslugi_podatki

    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 11, 7), okres="2026-11", kwota=Decimal("1073.00")
    )
    dokument_id = dokumenty_model.zapisz_dokument(
        conn, rodzaj="inny", sciezka="przelew.pdf", zrodlo="recznie", hash_sha256="h-przelew", rozmiar_bajtow=3
    )
    dokumenty_model.powiaz_z_encja(conn, dokument_id, encja_typ="wplata", encja_id=wplata_id)
    zdanie = uslugi_podatki.usun_wplate(cfg, conn, wplata_id, kontekst=_kontekst("usunięcie z potwierdzeniem"))
    conn.commit()

    assert wplata_id not in _id_wplat(conn, wplaty.RODZAJ_ZALICZKA_PIT)
    assert tuple(conn.execute("SELECT encja_typ, encja_id FROM dokument WHERE id = ?", (dokument_id,)).fetchone()) == (
        None,
        None,
    )
    assert zdanie is not None and "w rejestrze dokumentów" in zdanie
    assert "--plik" in zdanie


def test_skladka_po_zlozeniu_dra_da_sie_usunac_bo_dra_nie_czyta_wplat(cfg, conn):
    """Decyzja (doradca P2): DRA deklaruje należne składki, nie czyta wpłat. Bramka jej nie sprawdza,
    bo odmowa zostawiłaby błędną wpłatę bez wyjścia. Złożenie DRA nie blokuje."""
    _zloz(conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-11")
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, data_wplaty=date(2026, 12, 7), okres="2026-11", kwota=Decimal("200.00")
    )
    _usun(cfg, conn, wplata_id)
    assert wplata_id not in _id_wplat(conn, wplaty.RODZAJ_SKLADKA_ZDROWOTNA)


def test_wplata_vat_po_zlozeniu_jpk_v7k_da_sie_usunac_bo_jpk_nie_czyta_wplat(cfg, conn):
    """Decyzja (odstępstwo od HIGH 2, decyzja właściciela 4): deklaracja JPK
    deklaruje należny VAT i nie czyta wpłat — program liczy P_51 z rejestrów.
    Złożenie kwartalnego JPK_V7K (odnotowane nowym kanałem `jpk_v7k`, który
    predykat `WARUNEK_JPK_V7K` liczy tak samo jak wysyłkę programu) nie
    blokuje usunięcia ani zapisu wpłaty VAT za miesiąc kwartału; odmowa
    zostawiłaby błędną wpłatę bez drogi naprawy, jak przy DRA."""
    _zloz(conn, kanal="jpk_v7k", rodzaj="JPK_V7K", okres="2026-09")
    wplata_id = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_VAT, data_wplaty=date(2026, 10, 20), okres="2026-09", kwota=Decimal("2540.00")
    )
    _usun(cfg, conn, wplata_id)
    assert wplata_id not in _id_wplat(conn, wplaty.RODZAJ_VAT)
    nowa = _zapisz(
        cfg,
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_tekst="2026-10-21",
        okres="2026-09",
        kwota_tekst="2540,00",
    )
    assert _id_wplat(conn, wplaty.RODZAJ_VAT) == [nowa]


def test_cofniecie_odrzucenia_wraca_pozycje_do_nierozliczonych_z_dziennikiem(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("odrzucenie do cofnięcia"))
    assert uslugi_bank.nierozliczone_pozycje(conn, "2026-11") == ()
    uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("cofnięcie odrzucenia"))
    assert [p.pozycja_id for p in uslugi_bank.nierozliczone_pozycje(conn, "2026-11")] == [pozycja_id]
    assert len(bank_reguly.propozycje(cfg, conn)) == 1
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'bank_propozycja_cofnieta'"
    ).fetchone()[0]
    assert wpisy == 1


def test_druga_pozycja_tego_samego_przelewu_nie_tworzy_drugiej_wplaty(cfg, conn):
    """Ten sam przelew zaimportowany dwa razy (MT940 i CSV, inny opis, więc inny hash) daje dwie pozycje.
    Pierwsze zatwierdzenie tworzy wpłatę i ją dowiązuje. Drugie ma być odmową: zaliczka 1073,00 zł nie może
    liczyć się dwa razy. Odmowa nie zostawia decyzji ani drugiej wpłaty."""
    pierwsza = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    uslugi_bank.zatwierdz_propozycje(cfg, conn, pierwsza, kontekst=_kontekst("pierwsze zatwierdzenie"))
    druga = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017 (CSV)", rachunek=MIKRO)

    with pytest.raises(BankError, match="powiązana z inną pozycją") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, druga, kontekst=_kontekst("drugie zatwierdzenie"))

    assert wyjatek.value.kod == "bank.wplata_juz_powiazana"
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)) == 1
    assert bank_reguly.decyzja_pozycji(conn, druga) is None


def test_cofniecie_bez_decyzji_odmawia(cfg, conn):
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=_kontekst("brak decyzji"))
    assert wyjatek.value.kod == "bank.brak_decyzji"


def test_tytuly_zaliczek_z_tytul_przelewu_daja_rodzaj_i_okres_w_obie_strony():
    """Uwaga C286#1: każdy tytuł zaliczki, który program składa sam (`mikrorachunek.tytul_przelewu`),
    odczytuje się z powrotem jako ta sama wpłata i ten sam okres. Sam symbol bez okresu
    (PIT, CIT, PPE) nie daje rodzaju. Okres `26M08` to 2026-08 (policzone ręcznie)."""
    oczekiwane = {
        "PPL": "zaliczka_pit",
        "PIT": "zaliczka_pit",
        "CIT": "zaliczka_cit",
        "PPE": "zaliczka_ryczaltu",
    }
    for symbol, rodzaj in oczekiwane.items():
        tytul = mikrorachunek.tytul_przelewu(symbol, rok=2026, miesiac=8, nip=NIP_TESTOWY)
        assert tytul == f"{symbol} 26M08 / NIP 1122003017"
        assert bank_reguly._z_tytulu(tytul, podatek=True)[:2] == (rodzaj, "2026-08"), tytul
    for symbol in ("PIT", "CIT", "PPE"):
        assert bank_reguly._z_tytulu(symbol, podatek=True)[0] is None, symbol


def test_zaliczka_cit_za_kwartal_przecinajacy_lamany_rok_nie_ma_okresu(conn):
    """Okres obrotowy 1.06.2025-31.05.2026, potem 1.06.2026-31.05.2027.
    Kwartał IV-VI 2026 przecina granicę okresów, więc `CIT 26K02` nie mówi, którego okresu zaliczka to dotyczy:
    okres zostaje `None`. Kwartał VII-IX 2026 leży w jednym okresie, więc `CIT 26K03` daje 2026-09 (3 x 3).
    VAT za ten sam kwartał zostaje na kwartale kalendarzowym: `JPK-V7K 26K02` daje 2026-06 (2 x 3)."""
    from eliczydlo.ksiegi import model as ksiegi_model

    ksiegi_model.otworz_okres(conn, nazwa="2025/2026", data_od=date(2025, 6, 1), data_do=date(2026, 5, 31))
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 6, 1), data_do=date(2027, 5, 31))
    przecina = lambda koniec: bank_reguly._przecina_okresy_obrotowe(conn, koniec)  # noqa: E731

    assert bank_reguly._z_tytulu("CIT 26K02", podatek=True, przecina_okres=przecina)[:2] == ("zaliczka_cit", None)
    assert bank_reguly._z_tytulu("CIT 26K03", podatek=True, przecina_okres=przecina)[:2] == ("zaliczka_cit", "2026-09")
    assert bank_reguly._z_tytulu("JPK-V7K 26K02", podatek=True, przecina_okres=przecina)[:2] == ("vat", "2026-06")
    # Bez połączenia z księgami nie ma okresów do sprawdzenia: zachowanie jak dotychczas.
    assert bank_reguly._z_tytulu("CIT 26K02", podatek=True)[:2] == ("zaliczka_cit", "2026-06")


def test_zaliczka_cit_za_kwartal_z_poczatkiem_dzialalnosci_w_tym_kwartale_ma_okres(conn, cfg_spolki, tmp_path):
    """Spółka zaczęła działalność 15.05.2026, pierwszy okres 15.05.2026-31.12.2026.
    Kwartał IV-VI 2026 nie przecina okresów: 1-14.05 nie ma działalności, więc `CIT 26K02` daje 2026-06 (2 x 3).
    Gdy data rozpoczęcia wypada poza tym kwartałem (14.07.2026 w `cfg_spolki`), okres zostaje `None`, jak dotąd."""
    from eliczydlo.ksiegi import model as ksiegi_model

    ksiegi_model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 5, 15), data_do=date(2026, 12, 31))
    cfg_od_15_maja = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa spółka", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 5, 15)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "zus": {"rachunek_skladkowy": NRS_TESTOWY},
        },
    )
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-5000.00"), opis="CIT 26K02 / NIP 1122003017", rachunek=MIKRO, data_waluty="2026-06-20"
    )
    wiersz = conn.execute(
        "SELECT id, kwota, opis, kontrahent_rachunek, data_waluty FROM wyciag_pozycja WHERE id = ?",
        (pozycja_id,),
    ).fetchone()

    od_15_maja = bank_reguly.zbadaj(cfg_od_15_maja, wiersz, bank_reguly.reguly(conn), conn=conn)
    od_lipca = bank_reguly.zbadaj(cfg_spolki, wiersz, bank_reguly.reguly(conn), conn=conn)

    assert od_15_maja is not None
    assert od_15_maja.rodzaj_wplaty == "zaliczka_cit"
    assert od_15_maja.okres == "2026-06"
    assert od_lipca is not None
    assert od_lipca.okres is None


def test_zatwierdzenie_kwartalnej_zaliczki_pit_zapisuje_wplate_za_ostatni_miesiac(cfg, conn):
    """Tytuł `PPL 26K03` (III kwartał 2026) daje zaliczkę PIT za wrzesień 2026, czyli `2026-09`.
    Wpłata idzie tą samą ścieżką co miesięczna, z okresem ostatniego miesiąca kwartału."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26K03 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg, conn, pozycja_id, kontekst=kontekst_testowy("kwartalna zaliczka PIT")
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["zaliczka_pit"]
    assert wynik.okres == "2026-09"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)[0]
    assert wiersz.okres == "2026-09"
    assert wiersz.kwota == Decimal("1073.00")


def test_tytul_bez_symbolu_na_mikrorachunku_odmawia_bez_zapisu(cfg, conn):
    """Tytuł `26M11` bez symbolu na mikrorachunku daje propozycję bez rodzaju wpłaty.
    Zatwierdzenie odmawia kodem `bank.propozycja_rodzaj_wplaty` i nie zapisuje ani wpłaty, ani decyzji.
    Mutacja `korekta_rodzaju or propozycja.rodzaj_wplaty or "zaliczka_pit"` zapisuje tu zaliczkę PIT,
    więc ten test jest czerwony przy takiej zmianie."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="26M11 / NIP 1122003017", rachunek=MIKRO)
    with pytest.raises(BankError) as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("tytuł bez symbolu"))
    assert wyjatek.value.kod == "bank.propozycja_rodzaj_wplaty"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


# Propozycja podaje kwotę w złotych. Rachunek w innej walucie albo bez waluty nie daje propozycji
# i odmawia zatwierdzenia z powodem. Ręcznie: wypływ -250,00 EUR; przed poprawką wpłata 250,00 zł.
def test_rachunek_w_eur_nie_daje_propozycji_i_odmawia_zatwierdzenia(cfg, conn):
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR'")
    pozycja_id = _pozycja(conn, kwota=Decimal("-250.00"), opis="PPL 26M11", rachunek=MIKRO)
    assert bank_reguly.propozycje(cfg, conn) == ()
    with pytest.raises(BankError, match="walutę EUR") as wyjatek:
        uslugi_bank.zatwierdz_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("zatwierdzenie z EUR"))
    assert wyjatek.value.kod == "bank.propozycja_waluta"
    assert wplaty.lista(conn) == []
    assert bank_reguly.decyzja_pozycji(conn, pozycja_id) is None


def test_poprawka_okresu_i_rodzaju_wygrywa_z_tytulu(cfg, conn):
    """Tytuł `PPL 26M11` daje zaliczkę PIT za 2026-11. Poprawka przy zatwierdzeniu (okres 2026-10,
    rodzaj VAT, który JDG płaci) idzie do wiersza wpłaty zamiast wartości z tytułu. Mutacja
    `propozycja.okres or korekta_okresu` (albo `propozycja.rodzaj_wplaty or korekta_rodzaju`) zostawia
    wartości z tytułu i ten test jest czerwony."""
    pozycja_id = _pozycja(conn, kwota=Decimal("-1073.00"), opis="PPL 26M11 / NIP 1122003017", rachunek=MIKRO)
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("poprawka okresu i rodzaju"),
        okres="2026-10",
        rodzaj_wplaty="vat",
    )
    assert [w.rodzaj for w in wynik.wplaty] == ["vat"]
    assert wynik.okres == "2026-10"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_VAT)[0]
    assert wiersz.okres == "2026-10"
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT) == []


def test_zaliczka_cit_na_granicy_okresow_zapisuje_okres_wskazany_przy_zatwierdzeniu(cfg_spolki, conn):
    """Luty 2027 dzieli granicę okresów: 2026/2027 kończy się 14.02.2027, likwidacja zaczyna się 15.02.2027.
    Zaliczka CIT z tytułu `CIT 27M02` bez wskazanego okresu jest odmawiana, a z okresem `przed` zapisuje
    wpłatę 300,00 zł z tym okresem. Ręcznie: okres 2026/2027 ma nr `przed`, wpłata 300,00 zł.
    Mutacja nieprzekazująca `okres_obrotowy_id` do `zapisz_wplate` zapisuje wpłatę bez okresu, więc test jest czerwony.
    Na starym kodzie pierwsze wywołanie z `okres_obrotowy_id` pada na TypeError, bo parametr nie istnieje."""
    from eliczydlo.ksiegi import model as ksiegi_model

    przed = ksiegi_model.otworz_okres(
        conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 2, 14), zamkniecie_znane=True
    )
    ksiegi_model.otworz_okres(conn, nazwa="likwidacja", data_od=date(2027, 2, 15), data_do=date(2027, 6, 30))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-300.00"), opis="CIT 27M02 / NIP 1122003017", rachunek=MIKRO, data_waluty="2027-02-20"
    )
    with pytest.raises(NieprawidloweDaneError) as bez_okresu:
        uslugi_bank.zatwierdz_propozycje(cfg_spolki, conn, pozycja_id, kontekst=_kontekst("zaliczka CIT bez okresu"))
    assert bez_okresu.value.kod == wplaty.KOD_WPLATA_NA_GRANICY
    assert wplaty.lista(conn) == []
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg_spolki,
        conn,
        pozycja_id,
        kontekst=_kontekst("zaliczka CIT z okresem"),
        okres_obrotowy_id=przed,
    )
    assert [w.rodzaj for w in wynik.wplaty] == [wplaty.RODZAJ_ZALICZKA_CIT]
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT)[0]
    assert wiersz.okres == "2027-02" and wiersz.okres_obrotowy_id == przed


def test_poprawiona_data_wplaty_z_innego_roku_trafia_do_wiersza(cfg, conn):
    """Waluta przelewu 2027-01-02, zapłacono 2026-12-31: właściciel poprawia datę przy zatwierdzeniu.
    Kolumna `data_wplaty` wiersza ma datę poprawkę (2026-12-31), a nie datę waluty (2027-01-02).
    Mutacja `data_koncowa = propozycja.data_wplaty` zapisuje 2027-01-02 i ten test jest czerwony."""
    pozycja_id = _pozycja(
        conn,
        kwota=Decimal("-1073.00"),
        opis="PPL 26M11 / NIP 1122003017",
        rachunek=MIKRO,
        data_waluty="2027-01-02",
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("poprawiona data z innego roku"),
        data_wplaty="2026-12-31",
    )
    assert wynik.okres == "2026-11"
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT)[0]
    assert [w.wplata_id for w in wynik.wplaty] == [wiersz.id]
    assert wiersz.data_wplaty == date(2026, 12, 31)
    assert wiersz.okres == "2026-11"


# Pozycja pasująca do mikrorachunku, ale z rachunku własnego spoza kartoteki, nie daje propozycji i wraca z powodem.
# Pozycja bez żadnej reguly (zakup biurowy) nie trafia na listę pominiętych: nie ma czego wyjaśniać.
def test_pominiete_pozycje_podaja_brak_rachunku_w_kartotece(cfg, conn):
    pozycja_id = _dodaj_pozycje(
        conn, rachunek_wlasny="PL99", kwota=Decimal("-250.00"), opis="PPL 26M11", kontrahent_rachunek=MIKRO
    )
    _dodaj_pozycje(conn, rachunek_wlasny="PL99", kwota=Decimal("-40.00"), opis="Zakup biurowy")

    assert bank_reguly.propozycje(cfg, conn) == ()
    pominiete = bank_reguly.pominiete(cfg, conn)
    assert [(m.pozycja_id, m.kwota) for m in pominiete] == [(pozycja_id, Decimal("-250.00"))]
    assert "nie ma w kartotece" in pominiete[0].powod


def test_pominiete_pozycje_z_rachunku_w_eur_podaja_walute(cfg, conn):
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR'")
    pozycja_id = _pozycja(conn, kwota=Decimal("-250.00"), opis="PPL 26M11", rachunek=MIKRO)

    pominiete = bank_reguly.pominiete(cfg, conn)
    assert [m.pozycja_id for m in pominiete] == [pozycja_id]
    assert "walutę EUR" in pominiete[0].powod


def test_rachunek_bez_waluty_nie_daje_propozycji_zgadywanego_pln(cfg, conn):
    conn.execute("UPDATE rachunek_bankowy SET waluta = NULL")
    pozycja_id = _pozycja(conn, kwota=Decimal("-250.00"), opis="PPL 26M11", rachunek=MIKRO)
    assert bank_reguly.propozycje(cfg, conn) == ()
    with pytest.raises(BankError, match="nie ma waluty") as wyjatek:
        uslugi_bank.odrzuc_propozycje(cfg, conn, pozycja_id, kontekst=_kontekst("odrzucenie bez waluty"))
    assert wyjatek.value.kod == "bank.propozycja_waluta"
    assert conn.execute("SELECT COUNT(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0


def test_powtorzona_skladka_zdrowotna_z_przelewu_ostrzega_numerem_pierwszej_wplaty(cfg, conn):
    """Składka zdrowotna 500,00 zł za 2026-03 zatwierdzona z przelewu (wpłata pierwsza). Ta sama wpłata wpisana ręcznie:
    ten sam rodzaj, okres, data i kwota. Zapis idzie (dwie równe raty są możliwe), a zdanie wskazuje pierwszą wpłatę
    numerem i datą. Liczby: 500,00 zł, w bazie przed zapisem jedna wpłata, po nim dwie."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-500.00"), opis="ZUS składki za 03.2026", rachunek=NRS_CYFRY, data_waluty="2026-03-10"
    )
    zatwierdzona = uslugi_bank.zatwierdz_propozycje(
        cfg,
        conn,
        pozycja_id,
        kontekst=kontekst_testowy("zdrowotna z przelewu"),
        okres="2026-03",
        podzial={"skladka_zdrowotna": "500,00"},
    )
    pierwsza_id = zatwierdzona.wplaty[0].wplata_id
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)) == 1

    wynik = uslugi_podatki.zapisz_wplate_i_tytul(
        cfg,
        conn,
        kontekst=kontekst_testowy("reczny wpis tej samej wplaty"),
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_tekst="2026-03-10",
        okres="2026-03",
        kwota_tekst="500,00",
    )

    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA)) == 2
    assert wynik.id != pierwsza_id
    assert f"Taka sama wpłata jest już wpisana: wpis #{pierwsza_id} z datą 2026-03-10" in wynik.zdanie


def test_powtorzona_wplata_skladek_platnika_ostrzega_w_komunikacie(cfg, conn):
    """Składki płatnika za DRA 2026-12 w JDG bez listy: dwie wpłaty 500,00 zł z tą samą datą (20.01.2027).
    Pierwsza nie ma ostrzeżenia, druga wskazuje pierwszą wpłatę numerem i datą. Oba zapisy przechodzą."""
    kontekst = kontekst_testowy("wpłata składek")
    pierwsza = uslugi_place.zaplac_skladki_platnika(
        cfg, conn, kontekst=kontekst, okres="2026-12", data_tekst="2027-01-20", kwota_tekst="500,00"
    )
    assert "Taka sama wpłata" not in pierwsza.komunikat

    druga = uslugi_place.zaplac_skladki_platnika(
        cfg, conn, kontekst=kontekst, okres="2026-12", data_tekst="2027-01-20", kwota_tekst="500,00"
    )

    assert druga.wplata_id != pierwsza.wplata_id
    assert len(wplaty.lista(conn, rodzaj=wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA)) == 2
    assert (
        f"Taka sama wpłata jest już wpisana: wpis #{pierwsza.wplata_id} z datą 2027-01-20" in druga.komunikat
    )


def _cit_na_granicy_bez_okresu(conn):
    """Zaliczka CIT za 2027-02 zapisana, zanim granica okresów rozdzieliła miesiąc: wtedy jeszcze nie wymaga okresu.
    Dopiero potem otwiera się likwidację od 15.02.2027, więc wpłata zostaje bez okresu (jak w ekranie CIT).
    Zwraca (id okresu 2026/2027, id likwidacji, id wpłaty)."""
    from eliczydlo.ksiegi import model as ksiegi_model

    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
    przed = ksiegi_model.otworz_okres(
        conn, nazwa="2026/2027", data_od=date(2026, 7, 1), data_do=date(2027, 2, 14), zamkniecie_znane=True
    )
    reczna = wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT, data_wplaty=date(2027, 2, 20), okres="2027-02",
        kwota=Decimal("300.00"),
    )
    likwidacja = ksiegi_model.otworz_okres(
        conn, nazwa="likwidacja", data_od=date(2027, 2, 15), data_do=date(2027, 6, 30)
    )
    return przed, likwidacja, reczna


def test_dowiazanie_zaliczki_bez_okresu_uzupelnia_okres_z_dziennikiem(cfg_spolki, conn):
    """Przelew 300,00 zł za CIT 27M02 zatwierdzony z okresem 2026/2027 dowiązuje istniejącą wpłatę bez okresu i
    ustawia jej okres: wiersz `wplata` niesie numer okresu, a dziennik ma jedno `wplata_okres_ustalony`.
    Na starym kodzie dowiązanie ignoruje podany okres, więc wiersz zostaje bez okresu i asercja pada."""
    przed, _likwidacja, reczna = _cit_na_granicy_bez_okresu(conn)
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-300.00"), opis="CIT 27M02 / NIP 1122003017", rachunek=MIKRO, data_waluty="2027-02-20"
    )
    wynik = uslugi_bank.zatwierdz_propozycje(
        cfg_spolki, conn, pozycja_id, kontekst=_kontekst("dowiązanie z okresem"), okres_obrotowy_id=przed
    )
    assert [(w.wplata_id, w.dowiazana) for w in wynik.wplaty] == [(reczna, True)]
    wiersz = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT)[0]
    assert wiersz.okres_obrotowy_id == przed
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wplata_okres_ustalony'"
    ).fetchone()[0] == 1


def test_dowiazanie_z_innym_okresem_niz_wpłaty_odmawia_bez_zmian(cfg_spolki, conn):
    """Wpłata już przypisana do likwidacji nie przechodzi do okresu 2026/2027 przez dowiązanie przelewu: program
    odmawia kodem `bank.okres_obrotowy_inny`, wpłata zostaje przy likwidacji, a decyzja nie jest zapisana.
    Na starym kodzie dowiązanie cicho dowiązuje wpłatę mimo innego okresu i zatwierdzenie się udaje."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    przed, likwidacja, reczna = _cit_na_granicy_bez_okresu(conn)
    uslugi_podatki.ustal_okres_wplaty_cit(
        cfg_spolki, conn, kontekst=_kontekst("ustal likwidację"), id_wplaty=reczna, okres_obrotowy_id=likwidacja
    )
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-300.00"), opis="CIT 27M02 / NIP 1122003017", rachunek=MIKRO, data_waluty="2027-02-20"
    )
    with pytest.raises(BankError) as blad:
        uslugi_bank.zatwierdz_propozycje(
            cfg_spolki, conn, pozycja_id, kontekst=_kontekst("dowiązanie z innym okresem"), okres_obrotowy_id=przed
        )
    assert blad.value.kod == "bank.okres_obrotowy_inny"
    assert wplaty.lista(conn, rodzaj=wplaty.RODZAJ_ZALICZKA_CIT)[0].okres_obrotowy_id == likwidacja
    assert conn.execute("SELECT COUNT(*) FROM bank_propozycja_decyzja").fetchone()[0] == 0


def test_okres_obrotowy_przy_prowizji_odmawia(cfg, conn):
    """Prowizja nie tworzy wpłaty, więc okres obrotowy przy jej zatwierdzeniu nie ma czego opisać: odmowa kodem
    `bank.okres_obrotowy_nie_dotyczy`, a nie cicha klasyfikacja. Na starym kodzie zatwierdzenie się udaje."""
    bank_reguly.wstaw_regule(
        conn, wzorzec="Prowizja za prowadzenie rachunku", rodzaj="prowizja", etykieta="Prowizja bankowa"
    )
    pozycja_id = _pozycja(conn, kwota=Decimal("-15.00"), opis="Prowizja za prowadzenie rachunku")
    with pytest.raises(BankError) as blad:
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=_kontekst("prowizja z okresem"), okres_obrotowy_id=1
        )
    assert blad.value.kod == "bank.okres_obrotowy_nie_dotyczy"


def test_okres_obrotowy_przy_zusie_odmawia_przed_podzialem(cfg, conn):
    """Przelew na rachunek składkowy ZUS z okresem obrotowym to odmowa kodem `bank.okres_obrotowy_nie_dotyczy`,
    zanim program zażąda podziału na składki. Na starym kodzie zatwierdzenie kończy się innym komunikatem
    (`bank.podzial_...`), więc kod się nie zgadza."""
    pozycja_id = _pozycja(
        conn, kwota=Decimal("-314.96"), opis="ZUS składki za 11.2026", rachunek=NRS_CYFRY, data_waluty="2026-12-07"
    )
    with pytest.raises(BankError) as blad:
        uslugi_bank.zatwierdz_propozycje(
            cfg, conn, pozycja_id, kontekst=_kontekst("zus z okresem"), okres_obrotowy_id=1
        )
    assert blad.value.kod == "bank.okres_obrotowy_nie_dotyczy"

