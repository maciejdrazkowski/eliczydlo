"""ODBIÓR TORU — syntetyczna spółka od założenia po bilans i JPK.

Zakres przepisany dosłownie, bo to on jest kontraktem tego pliku:

    Fixture podmiotu `sp_zoo` (trzeci NIP, trzecia baza, forma prawna),
    testowy plan kont, jeden scenariusz przechodzący cały łańcuch:

        podmiot zaloz --forma sp_zoo
          → bilans otwarcia (kapitał zakładowy)
          → faktura sprzedaży → FA(3) → dekret → rejestr VAT
          → faktura zakupu → dekret → rejestr VAT
          → wyciąg bankowy → dopasowanie → domknięcie rozrachunku
          → odpis amortyzacyjny (bilansowy)
          → zamknięcie miesiąca
          → zestawienie obrotów i sald: Wn = Ma ORAZ aktywa = pasywa
          → JPK_V7M z Podmiot1/OsobaNiefizyczna

## Dlaczego to wystarcza za odbiór, mimo braku realnej spółki

Zakres: „Księgowość podwójna niesie własną
kontrolę, której dane syntetyczne nie oszukują: jeżeli dekretacja gubi
grosz albo myli stronę, bilans próbny się nie domknie — i to niezależnie
od tego, czy liczby są prawdziwe."

Dlatego liczby scenariusza są wypisane w stałych WPROST, a nie liczone
wzorem — test, który liczy tak samo jak kod, przechodzi razem z jego
błędem. Suma bilansowa `_SUMA_BILANSOWA` jest złożona ręcznie z pozycji
wymienionych przy niej po nazwie.

## Czego ten odbiór NIE zastępuje

`[WIEDZA]`, cytat (`:665-670`): uruchomienie produkcyjne ksiąg
realnej spółki wymaga procedury — księgi równoległej przez kilka
okresów bez różnic wobec księgowego zewnętrznego. **Zielony bieg tego
pliku NIE znaczy „można księgować spółkę produkcyjnie".** Znaczy tyle, że
łańcuch programu jest przechodni i domyka się arytmetycznie na danych,
których nikt nie skonfrontował z rzeczywistością — bo spółka nie jest
jeszcze zarejestrowana.

## Kształt pliku

Jeden przebieg (`spolka_po_pelnym_obiegu`) buduje CAŁY łańcuch; każdy
test niżej pyta o jedną jego kotwicę i cytuje ją w docstringu. Podział
na testy zamiast jednej wielkiej funkcji jest po to, żeby raport z biegu
mówił, KTÓRY krok odbioru upadł, a nie „scenariusz nie przeszedł".
"""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from tests.stare_fikstury import oznacz_profil_vat, potwierdz_stawke_cit_testowo

from eliczydlo.ksiegi import osoba
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.ksef.numer import suma_kontrolna_ksef
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi.amortyzacja import WynikOdpisu
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import rejestr_podmiotow
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.stare_fikstury import (
    kontekst_testowy,
    uzupelnij_braki_konfiguracji,
    wstaw_rachunek_wlasny_domyslny,
)
from tests.test_rejestr_vat_model import plik_xml_zakupu

# ---------------------------------------------------------------------
# Podmiot odbioru — TRZECI NIP obok `NIP_TESTOWY` (JDG) i
# `NIP_TESTOWY_SPOLKA` (spółka fixture'u izolacji). Trzeci, a nie
# pożyczony, bo odbiór ma stać na własnej bazie: gdyby dzielił NIP z
# fixture'em izolacji, awaria jednego z nich czerwieniłaby drugi z
# powodu, którego żaden z nich nie mierzy.
# ---------------------------------------------------------------------
NIP_SPOLKI_ODBIORCZEJ = "1122003075"

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)

#: Zakup środka trwałego — serwer. Styczeń, żeby pierwsza rata
#: amortyzacji (miesiąc PO przyjęciu) mieściła się w okresie.
_ZAKUP = date(2027, 1, 15)
_TERMIN_ZAKUPU = date(2027, 1, 29)
_ZAKUP_NETTO = Decimal("12000.00")
_ZAKUP_VAT = Decimal("2760.00")
_ZAKUP_BRUTTO = Decimal("14760.00")
_NIP_DOSTAWCY = "1111111111"
_KONTO_DOSTAWCY = f"210.{_NIP_DOSTAWCY}"

#: Sprzedaż usługi. Marzec — ten sam miesiąc, za który powstaje JPK_V7M.
_SPRZEDAZ = date(2027, 3, 10)
_TERMIN_SPRZEDAZY = date(2027, 3, 24)
_ZAPLATA = date(2027, 3, 20)
_SPRZEDAZ_NETTO = Decimal("1000.00")
_SPRZEDAZ_VAT = Decimal("230.00")
_SPRZEDAZ_BRUTTO = Decimal("1230.00")
_NIP_ODBIORCY = "2222222222"
_KONTO_ODBIORCY = f"200.{_NIP_ODBIORCY}"
_OKRES_JPK = "2027-03"

#: Amortyzacja bilansowa: 12 000 × 20% / 12 = 200,00 zł miesięcznie.
_STAWKA = Decimal("0.20")
_RATA = Decimal("200.00")
_MIESIAC_ODPISU = "2027-02"

#: Kapitał zakładowy bierze się z `config.toml [spolka] kapital_zakladowy`
#: (`core.config.Konfiguracja.spolka_kapital_zakladowy`), a nie ze stałej
#: tego pliku — to jest pole, które procedura startu zostawia właścicielowi
#: do uzupełnienia jako PIERWSZĄ pozycję bilansu otwarcia. Wartość, którą
#: wpisuje tam fixture, stoi w `tests/conftest._UZUPELNIENIA_KONFIGURACJI`.
_KAPITAL = Decimal("5000.00")

#: Suma bilansowa złożona RĘCZNIE z pozycji, nie wzorem:
#:   aktywa  = 010 (12 000) − 070 (200) + 130 (5 000 + 1 230) + 222 (2 760)
#:   pasywa  = 800 (5 000) + wynik (1 000 − 200) + 210 (14 760) + 221 (230)
_SUMA_BILANSOWA = Decimal("20790.00")
_WYNIK = Decimal("800.00")

@dataclass(frozen=True)
class Przebieg:
    """Co powstało w jednym przejściu łańcucha odbiorczego."""

    cfg: Konfiguracja
    conn: sqlite3.Connection
    okres_id: int
    sprzedaz: ksiegi_dokumenty.WynikWystawieniaIZadekretowania
    zakup: ksiegi_dokumenty.WynikDekretacjiFaktury
    zakup_faktura_id: int
    pozycja_wyciagu_id: int
    domkniecie: ksiegi_dokumenty.WynikDomkniecia
    srodek_trwaly_id: int
    odpis: WynikOdpisu

def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=_SPRZEDAZ,
        data_sprzedazy=_SPRZEDAZ,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip=NIP_SPOLKI_ODBIORCZEJ,
            nazwa="Odbiorcza sp. z o.o.",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Testowo",
        ),
        nabywca=Podmiot(
            nip=_NIP_ODBIORCY,
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=_SPRZEDAZ_NETTO,
                stawka_vat="23",
            ),
        ),
    )

def _wstaw_fakture_zakupu(conn: sqlite3.Connection) -> int:
    """Faktura zakupu pobrana z KSeF wraz z dowodem w rejestrze dokumentów.

    Wstawiona wprost — z tego samego powodu, co w
    `test_uslugi_ksiegi_dokumenty._wstaw_fakture_sprzedazy`: pobieranie z
    KSeF ma własne testy i uderza w cudzą usługę, a przedmiotem tego
    kroku odbioru jest DROGA FAKTURY ZAKUPU PRZEZ KSIĘGI.

    Zakup z KSeF z prawem do odliczenia dostaje plik FA(3) obok bazy, bo
    `zasilanie_zakup` bez pliku odmawia (P_16, metoda kasowa)."""
    sciezka_xml = plik_xml_zakupu(conn, "zakup-odbior")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            hash_sha256_ksef, status_walidacji_xsd
        ) VALUES ('1111111111-20270115-A1B2C3-D4E5F6-A7', 'FZ 1/2027', ?, 'Dostawca Serwerów sp. j.', ?,
                  ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'hash-odbior', 'ok')
        """,
        (
            _NIP_DOSTAWCY,
            NIP_SPOLKI_ODBIORCZEJ,
            _ZAKUP.isoformat(),
            _ZAKUP.isoformat(),
            _ZAKUP.isoformat(),
            _ZAKUP.isoformat(),
            str(_ZAKUP_NETTO),
            str(_ZAKUP_VAT),
            str(_ZAKUP_BRUTTO),
            sciezka_xml,
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                              encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ 1/2027', ?, 'ksef',
                'faktura_zakupu', ?)
        """,
        (sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id

def _wstaw_pozycje_wyciagu(conn: sqlite3.Connection, *, faktura_id: int) -> int:
    """Pozycja wyciągu, którą `bank.dopasowanie` związał już z fakturą.

    Dopasowanie bankowe ma własne testy (`test_bank_*`) i ten plik go
    nie dotyka — mierzy DOMKNIĘCIE ROZRACHUNKU, czyli to, co program
    robi z gotowym dopasowaniem."""
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES ('PL27114020040000300201355387', ?, ?, 'Zapłata FV/2027/1',
                  'wyciag-odbior.mt940', 'mt940', 'hash-wyciag-odbior', ?, 'pewne')
        """,
        (_ZAPLATA.isoformat(), str(_SPRZEDAZ_BRUTTO), faktura_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)

def _przyjmij_serwer(conn: sqlite3.Connection) -> int:
    """Wiersz `srodek_trwaly` dla kupionego wyżej serwera.

    Ewidencja środków trwałych jest wspólna dla obu form prawnych, a jej
    jedyna dzisiejsza droga zapisu stoi w torze podatkowym
    (`kpir.srodki_trwale`), którego `ksiegi/**` nie importuje — dokładnie
    tak samo jak w `test_ksiegi_amortyzacja._przyjmij_skladnik`."""
    cur = conn.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika
        ) VALUES ('Serwer', '491', ?, ?, ?, 'srodek_trwaly')
        """,
        (_ZAKUP.isoformat(), str(_ZAKUP_NETTO), str(_STAWKA)),
    )
    conn.commit()
    return int(cur.lastrowid or 0)

@pytest.fixture
def spolka_po_pelnym_obiegu(tmp_path: Path):
    """CAŁY łańcuch odbiorczy, w kolejności, w jednym miejscu.

    Podmiot powstaje PROCEDURĄ (`uslugi.inicjacja.zaloz_podmiot`), nie
    ręcznie zbudowaną `Konfiguracja` — to jest ta sama zasada, którą
    zapisał fixture izolacji (`tests/conftest.py:692-700`):
    „fixture zbudowany ręcznie sprawdzałby, czy kod zgadza się z tą
    fikstrą; ten sprawdza, co dostaje właściciel po `podmiot zaloz`".

    Okres obrotowy NIE jest tu zamykany. Zamknięcie ma własny test niżej,
    bo jest czynnością nieodwracalną: fixture, który zamyka okres, odbiera
    wszystkim pozostałym testom możliwość zapytania o stan ksiąg PRZED
    zamknięciem."""
    wynik_zalozenia = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-odbiorcza",
        kontekst=kontekst_testowy("odbior", nip=NIP_SPOLKI_ODBIORCZEJ),
        nip=NIP_SPOLKI_ODBIORCZEJ,
        nazwa="Odbiorcza sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    uzupelnij_braki_konfiguracji(wynik_zalozenia.plik_config)
    cfg = core_config.wczytaj(sciezka_config=wynik_zalozenia.plik_config)
    conn = db.polacz(wynik_zalozenia.sciezka_bazy)
    kontekst = kontekst_testowy("odbior", nip=NIP_SPOLKI_ODBIORCZEJ)
    # Metoda JPK z profilu (art. 99 ust. 2 i 3): generacja za 2027 wymaga wiersza.
    oznacz_profil_vat(conn)

    # --- Księgi: okres obrotowy, plan kont, polityka rachunkowości ---
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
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
    # Załącznik nr 5 wymaga zatrudnienia do progów; kartoteka tej spółki nie ma umów o pracę.
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        zatrudnienie=Decimal("0"),
        oswiadczyl="Kierownik spółki",
        dzien=date(2027, 1, 20),
    )

    # --- Bilans otwarcia: kapitał zakładowy z UMOWY SPÓŁKI ---
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="130",
                strona="Wn",
                kwota=Decimal(cfg.spolka_kapital_zakladowy),
            ),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="800",
                strona="Ma",
                kwota=Decimal(cfg.spolka_kapital_zakladowy),
            ),
        ],
    )

    # --- Faktura zakupu -> dekret (środek trwały) -> rejestr VAT ---
    zakup_faktura_id = _wstaw_fakture_zakupu(conn)
    zakup = ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst,
        faktura_id=zakup_faktura_id,
        konto_kosztu="010",
        termin=_TERMIN_ZAKUPU,
        # Jawne argumenty (bez domyslnikow w uslugach). `srodek_trwaly=True`
        # to - fixture odbioru odzwierciedla zakup srodka trwalego.
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=True,
    )

    # --- Amortyzacja bilansowa: stawka jako DANA, potem odpis ---
    srodek_trwaly_id = _przyjmij_serwer(conn)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_trwaly_id, stawka=_STAWKA
    )
    odpis = uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek_trwaly_id,
        miesiac=_MIESIAC_ODPISU,
    )

    # --- Faktura sprzedaży: wystaw -> FA(3) -> dekret -> rejestr VAT ---
    wstaw_rachunek_wlasny_domyslny(
        conn,
        iban="PL27114020040000300201355387",
        nazwa_banku="mBank",
        wlasciciel_nazwa="Odbiorcza sp. z o.o.",
    )
    sprzedaz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _zbuduj_dane,
        kontekst=kontekst,
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN_SPRZEDAZY,
        tryb="offline",
        # Data 2027: tryb offline z jawnym przypadkiem awaryjnym
        # (niedostępność KSeF, art. 106nh ustawy o VAT).
        offline_przypadek="niedostepnosc",
    )

    # --- Wyciąg bankowy -> dopasowanie -> domknięcie rozrachunku ---
    pozycja_wyciagu_id = _wstaw_pozycje_wyciagu(
        conn, faktura_id=sprzedaz.wystawienie.faktura_id
    )
    domkniecie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst
    )

    # --- Kartoteka podatkowa CIT ---
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="pierwszy rok podatkowy — art. 19 ust. 1 pkt 2 ustawy o CIT",
    )
    potwierdz_stawke_cit_testowo(conn)

    yield Przebieg(
        cfg=cfg,
        conn=conn,
        okres_id=okres_id,
        sprzedaz=sprzedaz,
        zakup=zakup,
        zakup_faktura_id=zakup_faktura_id,
        pozycja_wyciagu_id=pozycja_wyciagu_id,
        domkniecie=domkniecie,
        srodek_trwaly_id=srodek_trwaly_id,
        odpis=odpis,
    )
    conn.close()

# ---------------------------------------------------------------------
# Krok 1 — założenie podmiotu procedurą, z formą prawną
# ---------------------------------------------------------------------

def test_krok1_podmiot_zalozony_procedura_prowadzi_ksiegi_handlowe(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`
    i wyprowadzenie rodzaju księgi z formy (`core.config.RODZAJ_KSIEGI`).

    Trzecia baza, trzeci NIP, forma prawna zapisana w `config.toml` —
    czyli to, czego macierz żąda od fixture'u  (`:644`)."""
    przebieg = spolka_po_pelnym_obiegu
    assert przebieg.cfg.forma_prawna == "sp_zoo"
    assert przebieg.cfg.rodzaj_ksiegi == "ksiegi_handlowe"
    assert przebieg.cfg.firma_nip == NIP_SPOLKI_ODBIORCZEJ
    # Kapitał zakładowy jest DANĄ z umowy spółki, nie stałą programu.
    assert Decimal(przebieg.cfg.spolka_kapital_zakladowy) == _KAPITAL

# ---------------------------------------------------------------------
# Krok 2 — bilans otwarcia
# ---------------------------------------------------------------------

def test_krok2_bilans_otwarcia_stawia_kapital_zakladowy_po_stronie_ma(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `ksiegi.bilans_otwarcia.wprowadz_bilans_otwarcia`.

    Kapitał zakładowy nie ma własnej tabeli i mieć nie będzie — jego
    kwota JEST saldem konta 800 (`uslugi.ksiegi.saldo_konta`). Kapitał stoi
    po stronie Ma, więc saldo ze znakiem (plus = Wn) wynosi minus kapitał."""
    przebieg = spolka_po_pelnym_obiegu
    assert uslugi_ksiegi.saldo_konta(przebieg.conn, konto_numer="800", na_dzien=_START) == -_KAPITAL

# ---------------------------------------------------------------------
# Krok 3 — faktura sprzedaży: wystawienie, dekret, rejestr VAT, rozrachunek
# ---------------------------------------------------------------------

def test_krok3_sprzedaz_wystawiona_zadekretowana_i_w_rejestrze_vat(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr`.

    Cztery skutki jednego wywołania, wszystkie w jednej transakcji:
    faktura w KSeF-owej postaci (FA(3) na dysku), dekret w dzienniku,
    wiersz w rejestrze VAT sprzedaży i otwarty rozrachunek z odbiorcą.

    MUTACJA-DOWOD: celem jest ogniwo „→ rejestr VAT" gałęzi
    SPRZEDAŻY, czyli wywołanie `rv_model.zasilanie_sprzedaz` w
    `uslugi.ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr`.
    Rozbrojenie go (`rejestr_vat_id = 0` zamiast wywołania) ma zaczerwienić
    DOKŁADNIE ten test i nic poza nim. Zmierzone: przed mutacją
    11 zielonych + 1 czerwony (`test_krok4_zakup_zasila_rejestr_
    vat_zakupu`), po mutacji 10 zielonych + 2 czerwone — dołożył się ten
    test, a dekret, rozrachunek, wyciąg, amortyzacja, bilans, zamknięcie,
    CIT i JPK zostały zielone. To znaczy, że krok 3 odbioru mierzy
    RÓWNIEŻ rejestr VAT, a nie sam dekret."""
    przebieg = spolka_po_pelnym_obiegu
    wynik = przebieg.sprzedaz

    assert wynik.wystawienie.sciezka_xml.is_file()
    # Faktura offline bez numeru KSeF i bez certyfikatu KOD II nie dostaje PDF-u (`pdf_bez_kodu_ii`, commit
    # 3b00a7a63; pilnuje tego `test_dosylka_ksiegi_spolki.py`). Scena nie ma certyfikatu, więc PDF jest pusty.
    # `nie_dokonczono` odróżnia ten celowy brak od cichej awarii `generuj_pdf`, która też zostawia `None`.
    assert wynik.sciezka_pdf is None
    assert wynik.nie_dokonczono is None

    zapisy = ksiegi_dziennik.pozycje_dekretu(przebieg.conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (_KONTO_ODBIORCY, "Wn", _SPRZEDAZ_BRUTTO),
        ("700", "Ma", _SPRZEDAZ_NETTO),
        ("221", "Ma", _SPRZEDAZ_VAT),
    ]

    przebieg.conn.row_factory = sqlite3.Row
    wiersz = przebieg.conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)
    ).fetchone()
    assert wiersz is not None
    assert wynik.rozrachunek_id is not None
    assert wynik.konto_rozrachunkowe == _KONTO_ODBIORCY

# ---------------------------------------------------------------------
# Krok 4 — faktura zakupu: dekret i rejestr VAT
# ---------------------------------------------------------------------

def test_krok4_zakup_zadekretowany_na_srodek_trwaly_i_rozrachunek_dostawcy(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.ksiegi_dokumenty.zadekretuj_fakture_zakupu` ze
    schematem `zakup_krajowy` (`ksiegi.dekretacja.SCHEMATY`).

    Konto po stronie kosztu podaje WOŁAJĄCY — tu `010`, bo kupionym
    dobrem jest środek trwały, a nie usługa obca."""
    przebieg = spolka_po_pelnym_obiegu
    zapisy = ksiegi_dziennik.pozycje_dekretu(przebieg.conn, przebieg.zakup.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        ("010", "Wn", _ZAKUP_NETTO),
        ("222", "Wn", _ZAKUP_VAT),
        (_KONTO_DOSTAWCY, "Ma", _ZAKUP_BRUTTO),
    ]
    assert przebieg.zakup.rozrachunek_id is not None
    assert przebieg.zakup.konto_rozrachunkowe == _KONTO_DOSTAWCY

def test_krok4_zakup_zasila_rejestr_vat_zakupu(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica:, łańcuch  — „faktura zakupu → dekret →
    rejestr VAT" (`macierz-t6.md:651`).

    Ogniwo istnieje: `uslugi.ksiegi_dokumenty.zadekretuj_fakture_zakupu`
    zasila rejestr VAT zakupu W TEJ SAMEJ TRANSAKCJI, co dekret
    (`ksiegi_dokumenty.py:zadekretuj_fakture_zakupu`) — dokładnie ten sam
    inwariant, którym tor KPiR broni się nazwanym zdaniem
    (`uslugi/kpir.py:169-172`): „Koszt w księdze i podatek naliczony
    w rejestrze VAT muszą powstać razem albo wcale."

    Fixture `_wstaw_fakture_zakupu` + wywołanie kroku 4 kupuje serwer
    (środek trwały) z `srodek_trwaly=True` — test sprawdza więc
    NIE TYLKO że wiersz rejestru istnieje, ale że trafił do właściwych
    kolumn JPK_V7M: `srodek_trwaly = 1` i kwoty w `k_40`/`k_41` (nabycie
    środka trwałego), a nie w `k_42`/`k_43` (pozostałe nabycie) —
    `rejestr_vat/model.py:290` wybiera parę kolumn wyłącznie na
    podstawie tej flagi."""
    przebieg = spolka_po_pelnym_obiegu
    przebieg.conn.row_factory = sqlite3.Row
    wiersz = przebieg.conn.execute(
        "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (przebieg.zakup_faktura_id,),
    ).fetchone()
    assert wiersz is not None, (
        "Faktura zakupu spółki weszła do ksiąg (konto 222 obciążone), ale "
        "nie weszła do rejestru VAT zakupu — deklaracja VAT nie wykaże "
        "podatku naliczonego, który księgi już widzą."
    )
    assert wiersz["srodek_trwaly"] == 1
    assert wiersz["k_40"] == str(_ZAKUP_NETTO)
    assert wiersz["k_41"] == str(_ZAKUP_VAT)
    assert wiersz["k_42"] is None
    assert wiersz["k_43"] is None

# ---------------------------------------------------------------------
# Krok 5 — wyciąg bankowy domyka rozrachunek
# ---------------------------------------------------------------------

def test_krok5_wyciag_domyka_rozrachunek_odbiorcy_bez_udzialu_czlowieka(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu`
    (punkt odłożony przez migrację 0034 do chwili powstania mostu
    „dokument → dekret").

    Wpłata równa fakturze zamyka rozrachunek do zera; dekret wpłaty
    powstaje ze schematu `wplata_od_odbiorcy`, nie z dopasowania po
    kwocie."""
    przebieg = spolka_po_pelnym_obiegu
    assert len(przebieg.domkniecie.domkniete) == 1
    assert przebieg.domkniecie.pominiete == ()

    domkniete = przebieg.domkniecie.domkniete[0]
    assert domkniete.pozycja_id == przebieg.pozycja_wyciagu_id
    assert domkniete.kwota == _SPRZEDAZ_BRUTTO

    rozrachunek = uslugi_ksiegi.rozrachunek(przebieg.conn, domkniete.rozrachunek_id)
    assert rozrachunek.rozliczony is True
    assert rozrachunek.pozostalo == Decimal("0.00")

    # Rozrachunki i księga mówią to samo — kontrola, której żaden z
    # dwóch rejestrów nie przechodzi sam z siebie.
    uslugi_ksiegi.zgodnosc_rozrachunkow_z_ksiega(
        przebieg.conn, na_dzien=_KONIEC, konto_syntetyczne="200"
    ).sprawdz()

# ---------------------------------------------------------------------
# Krok 6 — odpis amortyzacyjny (bilansowy)
# ---------------------------------------------------------------------

def test_krok6_odpis_amortyzacyjny_wchodzi_dekretem_wn_400_ma_070(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny` i schemat
    odpisu z `ksiegi.dekretacja.SCHEMATY`.

    Rata liczy się od stawki BILANSOWEJ, wpisanej osobno — program nie
    kopiuje stawki podatkowej."""
    przebieg = spolka_po_pelnym_obiegu
    zapisy = ksiegi_dziennik.pozycje_dekretu(
        przebieg.conn, przebieg.odpis.dekret_id
    )
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        ("400", "Wn", _RATA),
        ("070", "Ma", _RATA),
    ]

# ---------------------------------------------------------------------
# Krok 7 — sprawozdanie PRZED zamknięciem: aktywa = pasywa
# ---------------------------------------------------------------------

def test_krok7_bilans_domyka_sie_aktywa_rowne_pasywom(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `ksiegi.sprawozdanie.Sprawozdanie.sprawdz` — kryterium
    odbioru CAŁEGO toru (`macierz-t6.md:655,:659-663`).

    Dwie kontrole naraz: aktywa = pasywa ORAZ wynik z pozycji RZiS =
    wynik z sald kont wynikowych. Sumy wypisane w stałych ręcznie, żeby
    test nie liczył ich tym samym wzorem, którym liczy je kod."""
    przebieg = spolka_po_pelnym_obiegu
    sprawozdanie = uslugi_ksiegi.sprawozdanie(przebieg.cfg, przebieg.conn, okres_id=przebieg.okres_id)

    sprawozdanie.sprawdz()
    assert sprawozdanie.zalacznik == "5"
    assert sprawozdanie.suma_aktywow == _SUMA_BILANSOWA
    assert sprawozdanie.suma_pasywow == _SUMA_BILANSOWA
    assert sprawozdanie.wynik_netto == _WYNIK

def test_krok7_zestawienie_obrotow_i_sald_domyka_sie_wn_rowne_ma(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `ksiegi.obroty_salda.ZestawienieObrotowISald.sprawdz`.

    Macierz nazywa tę kontrolę „jedyną kontrolą, na której opiera się
    odbiór P9" (`:849`): dekretacja, która gubi grosz albo myli stronę,
    rozbija ją niezależnie od tego, czy liczby są prawdziwe."""
    przebieg = spolka_po_pelnym_obiegu
    uslugi_ksiegi.obroty_i_salda(przebieg.conn, okres_id=przebieg.okres_id).sprawdz()

# ---------------------------------------------------------------------
# Krok 8 — zaliczka CIT
# ---------------------------------------------------------------------

def test_krok8_zaliczka_cit_liczy_sie_z_wyniku_ksiag(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.cit.zaliczka` — dochód podatkowy jako wynik
    RACHUNKOWY plus ewidencja różnic.

    Spółka nie zapisała ani jednej różnicy, więc dochód podatkowy
    równa się wynikowi ksiąg; stawka 9% bierze się ze statusu małego
    podatnika z kartoteki, nie z argumentu wywołania."""
    przebieg = spolka_po_pelnym_obiegu
    zaliczka = uslugi_cit.zaliczka(
        przebieg.cfg, przebieg.conn, okres_id=przebieg.okres_id, miesiac=_OKRES_JPK
    )
    assert zaliczka.dochod.wynik_rachunkowy == _WYNIK
    assert zaliczka.dochod.dochod == _WYNIK
    assert zaliczka.stawka == Decimal("0.09")
    assert zaliczka.zaplacono == Decimal("0.00")
    # 800 × 9 % = 72,00 zł narastająco. 72 zł nie przekracza progu z art. 25 ust. 18 (1000 zł), więc do wpłaty 0.
    assert zaliczka.podatek_narastajaco == Decimal("72.00")
    assert zaliczka.prog_nie_wplacania == Decimal("1000")
    assert zaliczka.do_zaplaty == Decimal("0")

# ---------------------------------------------------------------------
# Krok 9 — JPK_V7M spółki, walidacja wobec prawdziwej schemy
# ---------------------------------------------------------------------

def test_krok9_jpk_v7m_spolki_ma_osobe_niefizyczna_i_waliduje_sie_xsd(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.jpk.generuj_v7m` + gałąź `Podmiot1/
    OsobaNiefizyczna`.

    Walidacja wobec PRAWDZIWEJ schemy `JPK_V7M(3)_schemat.xsd`, offline —
    plik schemy leży w repo (`core.config.SCHEMATY_XSD_DOMYSLNE`), więc
    ten krok nie wychodzi w sieć. `xsd:choice` znaczy JEDNA z dwóch
    gałęzi, więc nieobecność `OsobaFizyczna` waży tu tyle samo, co
    obecność `OsobaNiefizyczna`."""
    przebieg = spolka_po_pelnym_obiegu
    # Spółka działa od 1.01.2027, więc luty nie ma deklaracji w programie: P_39 marca wpisuje człowiek, tu zero.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        przebieg.conn, _OKRES_JPK, "0", kontekst=kontekst_testowy("nadwyżka P_39 marca", nip=NIP_SPOLKI_ODBIORCZEJ)
    )
    wynik = uslugi_jpk.generuj_v7m(
        przebieg.cfg,
        przebieg.conn,
        _OKRES_JPK,
        kontekst=kontekst_testowy("JPK odbioru", nip=NIP_SPOLKI_ODBIORCZEJ),
    )

    walidator = WalidatorXSD(
        core_config.SCHEMATY_XSD_DOMYSLNE / "JPK_V7M(3)_schemat.xsd"
    )
    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert b"<OsobaNiefizyczna>" in wynik.xml_bytes
    assert b"<OsobaFizyczna>" not in wynik.xml_bytes
    assert "Odbiorcza sp. z o.o.".encode("utf-8") in wynik.xml_bytes
    assert wynik.sciezka_xml.is_file()

    # Marzec: jedna sprzedaż 1000,00 netto i 230,00 VAT. SprzedazWiersz ma w XSD minOccurs=0, więc pusta
    # ewidencja też przechodzi walidację; kwoty muszą to wykazać.
    assert wynik.xml_bytes.count(b"<SprzedazWiersz>") == 1
    assert b"<K_19>1000.00</K_19>" in wynik.xml_bytes
    assert b"<K_20>230.00</K_20>" in wynik.xml_bytes
    assert b"<PodatekNalezny>230.00</PodatekNalezny>" in wynik.xml_bytes

    # Zakup środka trwałego z 15.01.2027 (12 000 netto, VAT 2 760) wchodzi do JPK stycznia:
    # K_40 to podstawa nabycia środków trwałych, K_41 ich VAT.
    styczen = uslugi_jpk.generuj_v7m(
        przebieg.cfg,
        przebieg.conn,
        "2027-01",
        kontekst=kontekst_testowy("JPK odbioru", nip=NIP_SPOLKI_ODBIORCZEJ),
    )
    assert b"<K_40>12000.00</K_40>" in styczen.xml_bytes
    assert b"<K_41>2760.00</K_41>" in styczen.xml_bytes

# ---------------------------------------------------------------------
# Krok 10 — zamknięcie okresu i bilans PO zamknięciu
# ---------------------------------------------------------------------

def test_krok10_zamkniecie_okresu_przeksiegowuje_wynik_i_nie_rozbija_bilansu(
    spolka_po_pelnym_obiegu: Przebieg,
) -> None:
    """Kotwica: `uslugi.ksiegi.zamknij_okres` — przeksięgowanie wyniku na
    860, pieczęć zestawieniem obrotów i sald, blokada dalszego księgowania.

    Kontrola bilansowa musi przejść PO zamknięciu tak samo, jak przed
    nim: przeksięgowanie wyniku przenosi kwotę z kont wynikowych na 860 i
    nie ma prawa niczego zgubić po drodze."""
    przebieg = spolka_po_pelnym_obiegu
    # Pieczęć wymaga odpisu za każdy miesiąc roku (`ksiegi._wymagaj_kompletnych_ksiag`), a przebieg liczy tylko
    # luty. Marzec-grudzień to 10 rat po `_RATA`, więc wynik i bilans maleją o 10 × `_RATA`.
    for miesiac in range(3, 13):
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            przebieg.conn,
            kontekst=kontekst_testowy("odpis miesięczny", nip=NIP_SPOLKI_ODBIORCZEJ),
            srodek_trwaly_id=przebieg.srodek_trwaly_id,
            miesiac=f"2027-{miesiac:02d}",
        )
    wynik = uslugi_ksiegi.zamknij_okres(
        przebieg.conn,
        kontekst=kontekst_testowy("zamknięcie okresu", nip=NIP_SPOLKI_ODBIORCZEJ),
        okres_id=przebieg.okres_id,
    )
    assert wynik.wynik_finansowy == _WYNIK - 10 * _RATA
    assert wynik.dekret_wyniku_id is not None
    assert uslugi_ksiegi.pieczec_okresu(przebieg.conn, przebieg.okres_id) is not None

    uslugi_ksiegi.obroty_i_salda(przebieg.conn, okres_id=przebieg.okres_id).sprawdz()
    po_zamknieciu = uslugi_ksiegi.sprawozdanie(
        przebieg.cfg, przebieg.conn, okres_id=przebieg.okres_id
    )
    po_zamknieciu.sprawdz()
    assert po_zamknieciu.suma_aktywow == _SUMA_BILANSOWA - 10 * _RATA
    assert po_zamknieciu.suma_pasywow == _SUMA_BILANSOWA - 10 * _RATA

# ---------------------------------------------------------------------
# Higiena dowodowa — dokument nie kłamie o kodzie
# ---------------------------------------------------------------------

def test_zaden_test_nie_nosi_docstringu_czerwony_swiadomie() -> None:
    """Regułą twardą 3 (`AGENTS.md`) dokument w repo nie może kłamać
    o kodzie, a `test_krok4_zakup_zasila_rejestr_vat_zakupu` (
    spółki) kłamał w dwie strony: docstring twierdził, że ten konkretny
    test jest świadomie czerwony i że `zadekretuj_fakture_zakupu` nie
    dotyka rejestru VAT zakupu, mimo że test od dawna przechodził,
    a ogniwo istniało.

    Sprawdzenie mechaniczne, nie tylko punktowe: żaden INNY plik w
    `src/tests/` nie nosi tego samego zwrotu (ten plik jest wykluczony,
    bo musi go trzymać jako literał, żeby było czego szukać) — gdyby
    ktoś przywrócił go gdziekolwiek, ten test zaczerwieni się pierwszy."""
    ten_plik = Path(__file__).resolve()
    katalog_testow = ten_plik.parent
    napis = "TEN TEST JEST CZERWONY ŚWIADOMIE"
    znaleziska = [
        plik
        for plik in sorted(katalog_testow.rglob("*.py"))
        if plik != ten_plik and napis in plik.read_bytes().decode("utf-8")
    ]
    assert znaleziska == []

def test_plik_odbioru_nie_twierdzi_ze_ogniwa_nie_ma() -> None:
    """Druga połowa tego samego kłamstwa.

    Docstring `:510-541` mówił DWIE rzeczy naraz: że test jest świadomie
    czerwony (pilnuje tego test wyżej) i że `zadekretuj_fakture_zakupu`
    rejestru VAT zakupu nie dotyka — czyli że OGNIWA NIE MA. Drugie
    zdanie było fałszywe niezależnie od pierwszego i dlatego ma własną
    asercję: plik, który jest dowodem odbioru, nie może zapowiadać braku
    ogniwa, przez które właśnie przepuszcza fakturę (`test_ogniwo05_…`
    i `test_krok4_zakup_zasila_rejestr_vat_zakupu`).

    Zwrot składany jest z dwóch kawałków CELOWO: gdyby stał tu jako jeden
    literał, test czerwieniłby sam siebie — a ma obejmować także ten
    plik, nie tylko sąsiednie."""
    ten_plik = Path(__file__).resolve()
    zwrot = "ogniwo " + "nie istnieje"
    znaleziska = [
        plik
        for plik in sorted(ten_plik.parent.rglob("*.py"))
        if zwrot in plik.read_bytes().decode("utf-8")
    ]
    assert znaleziska == []

# =====================================================================
# ODBIÓR PRZEZ WIERSZ POLECEŃ — JEDNA baza, wszystkie ogniwa po kolei
#
# Przebieg wyżej (`spolka_po_pelnym_obiegu`) woła USŁUGI wprost i przez
# to mierzy warstwę `uslugi/**`, a nie drogę właściciela. 
# wypisała dziewięć rzeczy, których żaden
# test nie pokrywał NA PRZEBIEGU PRZEZ `main(argv)` — bo wcześniejsze testy
# mierzyły albo usługę, albo pojedyncze polecenie na świeżej bazie.
#
# Ten przebieg jedzie tą samą drogą, którą jedzie właściciel: każde
# ogniwo to jedno wywołanie `main(argv)`, a wszystkie stoją na JEDNEJ
# bazie, jedno po drugim. Świeża baza per test dowiodłaby, że każde
# polecenie działa OSOBNO — a pytanie odbioru brzmi, czy działają PO
# SOBIE: czy okres otwarty krok wcześniej wystarcza dekretowi, czy
# kartoteka CIT ustalona na początku roku odpowiada Skrzynce we wrześniu,
# czy `rozliczenie status` po wystawieniu faktury widzi ten sam miesiąc,
# co `rozliczenie pulpit`.
#
# Fixture jest MODULE-SCOPED z tego samego powodu — i dlatego wynik
# każdego ogniwa (kod wyjścia, wyjście na ekran, stan `kpir_wpis` PO tym
# ogniwie) zapisuje się w `PrzebiegCli`, zamiast być asertowany w
# środku budowania. Raport z biegu ma mówić, KTÓRE ogniwo pękło.
# =====================================================================

#: Rok BIEŻĄCY, nie zaszyty. `uslugi.pulpit.dane_pulpitu` liczy miesiące
#: bez dekretów wyłącznie względem „dziś", a `uslugi.skrzynka` bierze
#: okres z dnia dzisiejszego — dla roku 2027 oba zwróciłyby pustkę i
#: ogniwa 8 i 9 przechodziłyby nic nie mierząc (ten sam powód, co w
#: `test_cli_rozliczenie_skrzynka_pulpit.py`).
_DZIS_CLI = date.today()
_ROK_CLI = _DZIS_CLI.year
_START_CLI = date(_ROK_CLI, 1, 1)
_KONIEC_CLI = date(_ROK_CLI, 12, 31)
_OKRES_CLI = _DZIS_CLI.strftime("%Y-%m")
#: Pierwszy dzień miesiąca po `_DZIS_CLI`: zegar, przy którym `_OKRES_CLI` już się skończył. Program nie
#: domyka miesiąca w toku (`rozliczenie._miesiac_trwa`), a status i domknięcie dotyczą `_OKRES_CLI`.
_PO_MIESIACU_CLI = (_DZIS_CLI.replace(day=1) + timedelta(days=32)).replace(day=1)

#: Faktura sprzedaży nosi datę DZISIEJSZĄ („faktura
#: datowana na dzis, nie na zaszyty dzien sierpnia"), a termin płatności
#: przycięty jest do końca okresu obrotowego, żeby grudniowy bieg nie
#: wystawiał terminu spoza otwartego okresu.
_TERMIN_SPRZEDAZY_CLI = min(_DZIS_CLI + timedelta(days=14), _KONIEC_CLI)

#: Środek trwały kupiony w styczniu, pierwsza rata w lutym — miesiąc PO
#: przyjęciu, tak jak w przebiegu usługowym wyżej. Daty stałe wewnątrz
#: bieżącego roku, a nie liczone od „dziś": rata amortyzacji ma stać w
#: miesiącu INNYM niż faktura sprzedaży, bo inaczej ogniwo 9 (Pulpit) nie
#: odróżniłoby miesiąca z dekretem od miesiąca bez dekretu.
_ZAKUP_CLI = date(_ROK_CLI, 1, 15)
_TERMIN_ZAKUPU_CLI = date(_ROK_CLI, 1, 29)
_MIESIAC_ODPISU_CLI = f"{_ROK_CLI}-02"
#: P_39 bieżącego okresu: program nie zgaduje nadwyżki, gdy za poprzedni miesiąc nie ma deklaracji w
#: programie (`jpk nadwyzka-otwarcia`). Nadwyżka 2 760,00 zł z zakupu ze stycznia nie zmienia się w miesiącach
#: bez VAT, więc od lutego ma tyle samo; w styczniu nie ma poprzedniego miesiąca.
_NADWYZKA_OTWARCIA_CLI = Decimal("0.00") if _DZIS_CLI.month == 1 else Decimal("2760.00")

_NIP_SPOLKI_CLI = "1122003075"
_NIP_DOSTAWCY_CLI = "1111111111"
_NIP_ODBIORCY_CLI = "2222222222"
#: Numer KSeF faktury zakupu w postaci z XSD (35 znaków) i z sumą kontrolną CRC-8 z `ksef.numer`.
#: Data to `_ZAKUP_CLI`, więc numer zgadza się z fakturą w każdym roku, a nie tylko w roku, na który go wyliczono.
_CZESC_NR_KSEF_ZAKUP_CLI = f"{_NIP_DOSTAWCY_CLI}-{_ZAKUP_CLI:%Y%m%d}-A1B2C3D4E5F6"
_NR_KSEF_ZAKUP_CLI = f"{_CZESC_NR_KSEF_ZAKUP_CLI}-{suma_kontrolna_ksef(_CZESC_NR_KSEF_ZAKUP_CLI)}"
_IBAN_CLI = "PL27114020040000300201355387"

#: Cztery nazwy, których katalog eksportu spółki nie ma prawa dostać.
#: To są artefakty PODATKOWEJ księgi przychodów i
#: rozchodów: podmiot na księgach rachunkowych ich nie prowadzi, a plik z
#: taką nazwą w jego katalogu czyta się jak dowód, że prowadzi.
_PLIKI_TORU_KPIR = ("remanenty.csv", "srodki-trwale.csv", "zamkniecia.csv")

@dataclass(frozen=True)
class OgniwoCli:
    """Jedno wywołanie `main(argv)` razem z tym, co po nim zostało."""

    nazwa: str
    argv: tuple[str, ...]
    kod: int
    wyjscie: str
    #: `SELECT COUNT(*) FROM kpir_wpis` PO tym ogniwie. `None` tylko
    #: wtedy, gdy bazy jeszcze nie ma — ZMIERZONE: `podmiot zaloz`
    #: zostawia ją już zmigrowaną, więc na tym przebiegu liczbę ma każde
    #: ogniwo łącznie z pierwszym.
    kpir_wpis: int | None

@dataclass(frozen=True)
class PrzebiegCli:
    """Cały odbiór przez wiersz poleceń — jedna baza, wszystkie ogniwa."""

    plik_config: Path
    sciezka_bazy: Path
    #: Rok i miesiąc, na których stoi przebieg — pola, a nie stałe
    #: modułu, bo tę samą bazę czyta przebieg przez okno
    #: (`test_odbior_spolki_okno.py`) i ma pytać o TEN miesiąc, a nie
    #: liczyć go sobie drugi raz z kalendarza.
    rok: int
    okres: str
    #: Dzień, na który poszedł `rozliczenie skrzynka --na-dzien`. Etykiety
    #: „Dziś" i „Jutro" w wydruku są względne do tego dnia, więc bez niego
    #: nie da się ich przeliczyć na daty.
    dzis: date
    ogniwa: tuple[OgniwoCli, ...]
    #: Zawartość `dane/eksport/` zmierzona ZARAZ po `faktury wystaw` i
    #: przed czymkolwiek z toru KPiR — patrz `test_ogniwo04_katalog…`.
    eksport_po_fakturze: tuple[str, ...]
    zakup_faktura_id: int

    def ogniwo(self, nazwa: str) -> OgniwoCli:
        for pozycja in self.ogniwa:
            if pozycja.nazwa == nazwa:
                return pozycja
        raise AssertionError(
            f"Przebieg nie ma ogniwa {nazwa!r}; ma: "
            f"{[o.nazwa for o in self.ogniwa]}"
        )

def _ile_wierszy(sciezka_bazy: Path, tabela: str) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()

def _zawartosc(katalog: Path) -> tuple[str, ...]:
    if not katalog.is_dir():
        return ()
    return tuple(sorted(p.name for p in katalog.iterdir()))

def terminy_z_wydruku_skrzynki(wydruk: str, dzis: date) -> set[date]:
    """Daty terminów z linii `termin:` wydruku `rozliczenie skrzynka`.

    Linia niesie datę albo etykietę względną z `_termin_tekst`: „Dziś",
    „Jutro" albo „Po terminie od …". Etykiety przelicza się na datę względem
    `dzis`, czyli dnia, który poszedł do `--na-dzien`, więc wynik nie zależy
    od dnia biegu. „Po terminie" pomijamy jawnie: Pulpit trzyma przeterminowane
    w osobnej liście zaległości, a jego lista terminów zaczyna się od dziś.
    Nieznana etykieta to błąd, nie ciche pominięcie."""
    daty: set[date] = set()
    for tekst in re.findall(r"^    termin:  (.+?)[ \t\r]*$", wydruk, flags=re.MULTILINE):
        if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tekst):
            dzien, miesiac, rok = tekst.split(".")
            daty.add(date(int(rok), int(miesiac), int(dzien)))
        elif tekst == "Dziś":
            daty.add(dzis)
        elif tekst == "Jutro":
            daty.add(dzis + timedelta(days=1))
        elif tekst.startswith("Po terminie od "):
            continue
        else:
            raise AssertionError(f"nieznana etykieta terminu w wydruku Skrzynki: {tekst!r}")
    return daty


def terminy_skrzynki_do_pulpitu(skrzynka: str, dzis: date) -> set[date]:
    """Terminy Skrzynki, które ma nieść Pulpit podmiotu.

    Dwie pozycje Skrzynki nie są terminem podmiotu i Pulpit ich nie niesie: dosyłka dzisiejszej, offline
    wystawionej faktury (termin z dokumentu, dziś+1) oraz stawki podatkowe na następny rok (1 stycznia, data,
    od której program przestaje znać stawki). Dosyłka musi wystąpić dokładnie raz, żeby wykluczenie niczego
    nie omijało po cichu.
    """
    bloki = re.split(r"(?=^  \[)", skrzynka, flags=re.MULTILINE)
    dosylki = [b for b in bloki if "Dosyłka faktury" in b.split("\n")[0]]
    assert len(dosylki) == 1 and "czeka na wysłanie" in dosylki[0].split("\n")[0], dosylki
    # Pozycja stawek na nowy rok niesie źródło „Stawki" (linia `źródło:  Stawki` w wydruku). Tytuł zależy
    # od tego, czy rejestr ma moduł, a dla spółki brzmi „Niekompletne stawki na … dla spółki", więc filtr
    # idzie po źródle, nie po tytule.
    # Wyjaśnienie braku XML zakupu (kategoria „Do decyzji”, rodzaj `brak_xml` w `korekty_vat`) nie powstaje
    # w tej scenie: zakupy niosą plik FA(3) obok bazy (adc783d19), więc nie ma czego wyjaśniać. Oczekujemy
    # zera wprost, zamiast wykluczać pozycję, której nie ma.
    wyjasnienia = [
        b for b in bloki if re.match(r"^  \[[^\]]+\] Do decyzji: Do wyjaśnienia w korektach za ", b)
    ]
    assert wyjasnienia == [], wyjasnienia
    bloki = [
        b
        for b in bloki
        if b not in dosylki and not re.search(r"^    źródło:  Stawki$", b, flags=re.MULTILINE)
    ]
    return terminy_z_wydruku_skrzynki("\n".join(bloki), dzis)


def zbuduj_spolke_przez_wiersz_polecen(katalog: Path) -> PrzebiegCli:
    """Ogniwa odbioru przez `main(argv)`, po kolei: podmiot, okres, osoba, konto, CIT, rachunek, faktury,
    dekrety, środek trwały, odpis, status, skrzynka, pulpit, domknięcie miesiąca i JPK_V7M.

    Bilansu otwarcia, wyciągu z domknięciem rozrachunku, zamknięcia okresu ksiąg, sprawozdania i zestawienia
    obrotów i sald przez wiersz poleceń ten przebieg NIE przechodzi. Mierzy je fixture
    `spolka_po_pelnym_obiegu`, wołając usługi wprost.

    Funkcja, a nie fixture, bo ten sam łańcuch ma zasilić DWA przebiegi:
    ten (wiersz poleceń) i przebieg przez okno
    (`test_odbior_spolki_okno.py`). Gdyby okno budowało bazę własnym
    kodem, dowodziłoby, że okno działa na bazie zbudowanej pod okno —
    a pytanie brzmi, czy okno widzi to samo, co zobaczył wiersz poleceń.

    Wyjście każdego ogniwa przechwytywane jest `redirect_stdout`, a nie
    `capsys`: `capsys` jest funkcyjny, a przebieg ma być JEDEN dla całego
    modułu. Przechwytywany jest ten sam strumień, na który `main` pisze
    właścicielowi — nie napis składany przez test (reguła twarda 3)."""
    ogniwa: list[OgniwoCli] = []
    katalog_podmiotu = katalog / "spolka-odbiorcza"
    sciezka_bazy = katalog_podmiotu / "dane" / "eliczydlo.db"
    plik_config = katalog_podmiotu / "config.toml"

    # Rejestr podmiotów pod katalogiem tymczasowym — TUTAJ, a nie przez
    # fixture `_rejestr_podmiotow_pod_tmp` z conftestu: tamten jest
    # funkcyjny, a ten przebieg modułowy i powstaje ZANIM pytest go
    # postawi (fixture o szerszym zasięgu idzie pierwszy). Bez tego
    # `podmiot zaloz` odmawia zapisu do rejestru — słusznie, bo trafiłby
    # do prawdziwego `%APPDATA%\eliczydlo\podmioty.toml` właściciela.
    #
    # Podmiana obejmuje TYLKO to jedno ogniwo: pozostałe dostają podmiot
    # jawnie, przez `--config`, i rejestru nie czytają. Gdyby któreś
    # jednak go tknęło, odmówiłoby głośno — a test
    # `test_zadne_ogniwo_przebiegu_nie_wypisalo_sladu_stosu` pilnuje, że
    # żadne ogniwo nie wypisało `BŁĄD`.
    plik_rejestru = katalog / "rejestr" / "podmioty.toml"
    plik_rejestru.parent.mkdir(parents=True, exist_ok=True)

    def uruchom(nazwa: str, argv: list[str]) -> OgniwoCli:
        bufor = io.StringIO()
        with contextlib.redirect_stdout(bufor):
            kod = main(argv)
        ogniwo = OgniwoCli(
            nazwa=nazwa,
            argv=tuple(argv),
            kod=kod,
            wyjscie=bufor.getvalue(),
            kpir_wpis=(
                _ile_wierszy(sciezka_bazy, "kpir_wpis")
                if sciezka_bazy.is_file()
                else None
            ),
        )
        ogniwa.append(ogniwo)
        return ogniwo

    def z_configiem(nazwa: str, *reszta: str) -> OgniwoCli:
        return uruchom(nazwa, ["--config", str(plik_config), *reszta])

    # --- 1. podmiot zaloz --forma sp_zoo ------------------------------
    with pytest.MonkeyPatch.context() as podmiana:
        podmiana.setenv(rejestr_podmiotow.ZMIENNA_REJESTR, str(plik_rejestru))
        uruchom(
            "podmiot zaloz",
            [
                "podmiot", "zaloz",
                "--katalog", str(katalog_podmiotu),
                "--nip", _NIP_SPOLKI_CLI,
                "--nazwa", "Odbiorcza sp. z o.o.",
                "--data-rozpoczecia", _START_CLI.isoformat(),
                "--forma", "sp_zoo",
            ],
        )
    # Pola „DO UZUPEŁNIENIA" świeżego `config.toml` wypełnia ten sam
    # pomocnik, co pozostałe testy — podmiot odbioru ma być podmiotem
    # gotowym do pracy, a nie podmiotem sprzed pierwszej czynności.
    if plik_config.is_file():
        uzupelnij_braki_konfiguracji(plik_config)

    # --- 2. ksiegi okres otworz + zasiej plan kont --------------------
    z_configiem(
        "ksiegi okres otworz",
        "ksiegi", "okres", "otworz",
        "--nazwa", str(_ROK_CLI),
        "--od", _START_CLI.isoformat(),
        "--do", _KONIEC_CLI.isoformat(),
    )
    z_configiem(
        "ksiegi osoba ustal",
        "ksiegi", "osoba", "ustal",
        "--nazwa", "Anna Testowa",
        "--od", _START_CLI.isoformat(),
    )
    z_configiem(
        "ksiegi konto zasiej",
        "ksiegi", "konto", "zasiej", "--od", _START_CLI.isoformat(),
    )
    # Kartoteka VAT spółki zakłada się poleceniem kartoteki, tak jak robi to właściciel. Brama
    # JPK_V7M rozstrzyga metodę z tej kartoteki, więc bez wpisu generacja za okres odmawia.
    z_configiem(
        "vat-spolki ustal",
        "vat-spolki", "ustal",
        "--od", _START_CLI.isoformat(),
        "--status-vat", "czynny",
        "--podstawa", "zgłoszenie VAT-R",
        "--czestotliwosc-jpk", "miesieczna",
        "--metoda-kasowa", "nie",
    )

    # --- 3. cit profil ustal ------------------------------------------
    z_configiem(
        "cit profil ustal",
        "cit", "profil", "ustal",
        "--od", _START_CLI.isoformat(),
        "--status", "maly",
        "--zaliczki", "miesieczna",
        "--podstawa",
        "pierwszy rok podatkowy — art. 19 ust. 1 pkt 2 ustawy o CIT",
    )
    # Warunki stawki 9% (art. 19 ust. 1 pkt 2): człowiek je potwierdza, kurs z sieci
    # zastępuje atrapa. Bez tego zaliczka CIT spółki odmawia.
    konto_stawki = db.polacz(sciezka_bazy)
    try:
        potwierdz_stawke_cit_testowo(konto_stawki)
    finally:
        konto_stawki.close()

    # Rachunek własny jest warunkiem WSTĘPNYM wystawienia faktury dla obu
    # form prawnych (`FakturyError`, brak domyślnego rachunku), a nie ogniwem toru
    # spółki — stąd osobno, przed pomiarem katalogu eksportu.
    z_configiem(
        "bank rachunek dodaj",
        "bank", "rachunek", "dodaj", "--waluta", "PLN",
        "--nazwa", "Odbiorcza sp. z o.o.",
        "--iban", _IBAN_CLI,
        "--domyslny",
    )

    # --- 4. faktury wystaw --termin (tor ksiąg, offline) --------------
    # Katalog eksportu czyszczony PRZED wystawieniem, żeby jego stan po
    # ogniwie mówił o TYM ogniwie, a nie o tym, co zostawiła procedura
    # startu.
    katalog_eksportu = katalog_podmiotu / "dane" / "eksport"
    if katalog_eksportu.is_dir():
        shutil.rmtree(katalog_eksportu)
    z_configiem(
        "faktury wystaw",
        "faktury", "wystaw",
        "--rok", str(_ROK_CLI),
        "--data", _DZIS_CLI.isoformat(),
        "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", _NIP_ODBIORCY_CLI,
        "--nazwa", "Gmina Testowa",
        "--adres-l1", "ul. Urzędowa 5",
        "--adres-l2", "80-002 Testowo",
        "--pozycja", "Usługa testowa:1:szt:1000.00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
        "--tryb", "offline",
        "--termin", _TERMIN_SPRZEDAZY_CLI.isoformat(),
    )
    eksport_po_fakturze = _zawartosc(katalog_eksportu)

    # --- 5. ksiegi dekret zakup ---------------------------------------
    # Fakturę zakupu wstawia SQL z tego samego powodu, co w przebiegu
    # usługowym wyżej (`_wstaw_fakture_zakupu`): jej jedyną drogą do bazy
    # jest pobranie z KSeF, które ma własne testy i wychodzi w sieć.
    # Przedmiotem ogniwa jest DEKRETACJA, nie pobranie.
    conn = db.polacz(sciezka_bazy)
    try:
        zakup_faktura_id = _wstaw_fakture_zakupu_cli(conn)
    finally:
        conn.close()
    z_configiem(
        "ksiegi dekret zakup",
        "ksiegi", "dekret", "zakup",
        "--faktura-id", str(zakup_faktura_id),
        "--konto-kosztu", "010",
        "--termin", _TERMIN_ZAKUPU_CLI.isoformat(),
        "--odliczenie", "pelne",
        "--srodek-trwaly", "tak",
    )

    # --- 6. srodki-trwale przyjmij + stawka bilansowa + odpis ---------
    z_configiem(
        "srodki-trwale przyjmij",
        "srodki-trwale", "przyjmij",
        "--nazwa", "Serwer",
        "--kst", "491",
        "--data", _ZAKUP_CLI.isoformat(),
        "--wartosc", "12000.00",
        "--stawka", "0.20",
    )
    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT id FROM srodek_trwaly ORDER BY id DESC LIMIT 1"
        ).fetchone()
        srodek_trwaly_id = int(wiersz[0]) if wiersz is not None else 0
    finally:
        conn.close()
    # Stawka BILANSOWA osobno — program nie kopiuje tu stawki podatkowej,
    # choćby miała być ta sama.
    z_configiem(
        "ksiegi amortyzacja stawka",
        "ksiegi", "amortyzacja", "stawka",
        "--srodek", str(srodek_trwaly_id),
        "--stawka", "0.20",
    )
    z_configiem(
        "srodki-trwale odpis",
        "srodki-trwale", "odpis",
        "--id", str(srodek_trwaly_id),
        "--miesiac", _MIESIAC_ODPISU_CLI,
    )

    # Spółka istnieje od 1.01 tego roku, a w programie nie ma deklaracji za poprzedni miesiąc, więc P_39
    # okresu (nadwyżka do przeniesienia) nie jest znana. Program nie zgaduje: wpisuje ją człowiek z deklaracji
    # złożonej poza programem. Tu wpis jawny, zero, bo spółka nie miała nadwyżki. Bez tego `jpk v7m` odmawia.
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(
            conn, _OKRES_CLI, "0", kontekst=kontekst_testowy("nadwyżka otwarcia", nip=_NIP_SPOLKI_CLI)
        )
    finally:
        conn.close()

    # --- 7. rozliczenie status / skrzynka / pulpit --------------------
    with pytest.MonkeyPatch.context() as zegar:
        zegar.setattr(uslugi_rozliczenie, "_dzis", lambda: _PO_MIESIACU_CLI)
        z_configiem(
            "rozliczenie status", "rozliczenie", "status", "--okres", _OKRES_CLI
        )
    z_configiem(
        "rozliczenie skrzynka",
        "rozliczenie", "skrzynka", "--na-dzien", _DZIS_CLI.isoformat(),
    )
    z_configiem(
        "rozliczenie pulpit", "rozliczenie", "pulpit", "--rok", str(_ROK_CLI)
    )

    # --- 8. rozliczenie domknij (miękkie domknięcie) --------------
    with pytest.MonkeyPatch.context() as zegar:
        zegar.setattr(uslugi_rozliczenie, "_dzis", lambda: _PO_MIESIACU_CLI)
        z_configiem(
            "rozliczenie domknij", "rozliczenie", "domknij", "--okres", _OKRES_CLI
        )

    # --- 9. jpk v7m — BUDOWA pliku, bez wysyłki -----------------------
    z_configiem(
        "jpk nadwyzka-otwarcia",
        "jpk", "nadwyzka-otwarcia", "--okres", _OKRES_CLI, "--kwota", str(_NADWYZKA_OTWARCIA_CLI),
    )
    z_configiem("jpk v7m", "jpk", "v7m", "--okres", _OKRES_CLI)

    return PrzebiegCli(
        plik_config=plik_config,
        sciezka_bazy=sciezka_bazy,
        rok=_ROK_CLI,
        okres=_OKRES_CLI,
        dzis=_DZIS_CLI,
        ogniwa=tuple(ogniwa),
        eksport_po_fakturze=eksport_po_fakturze,
        zakup_faktura_id=zakup_faktura_id,
    )

def _wstaw_fakture_zakupu_cli(conn: sqlite3.Connection) -> int:
    """Faktura zakupu przebiegu przez wiersz poleceń — kopia kształtu
    `_wstaw_fakture_zakupu`, z datami tego przebiegu, i z plikiem FA(3) obok bazy."""
    sciezka_xml = plik_xml_zakupu(conn, "zakup-odbior-cli")
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            hash_sha256_ksef, status_walidacji_xsd
        ) VALUES (?, 'FZ 1/CLI', ?, 'Dostawca Serwerów sp. j.', ?,
                  ?, ?, ?, ?, '12000.00', '2760.00', '14760.00', 'PLN',
                  ?, 'hash-odbior-cli', 'ok')
        """,
        (
            _NR_KSEF_ZAKUP_CLI,
            _NIP_DOSTAWCY_CLI,
            _NIP_SPOLKI_CLI,
            _ZAKUP_CLI.isoformat(),
            _ZAKUP_CLI.isoformat(),
            _ZAKUP_CLI.isoformat(),
            _ZAKUP_CLI.isoformat(),
            sciezka_xml,
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo,
                              encja_typ, encja_id)
        VALUES ('faktura_zakupu', 'FZ 1/CLI', ?, 'ksef',
                'faktura_zakupu', ?)
        """,
        (sciezka_xml, faktura_id),
    )
    conn.commit()
    return faktura_id

@pytest.fixture(scope="module")
def przebieg_cli(tmp_path_factory: pytest.TempPathFactory) -> PrzebiegCli:
    return zbuduj_spolke_przez_wiersz_polecen(tmp_path_factory.mktemp("odbior-cli"))

#: Ogniwa przebiegu w kolejności, w jakiej idzie po nich właściciel.
#: Lista jest ASERCJĄ, nie dokumentacją: ogniwo dopisane do budowania i
#: niedopisane tutaj (albo odwrotnie) zatrzymuje bieg na pierwszym
#: teście, zamiast cicho wypaść z odbioru.
_KOLEJNOSC_OGNIW: tuple[str, ...] = (
    "podmiot zaloz",
    "ksiegi okres otworz",
    "ksiegi osoba ustal",
    "ksiegi konto zasiej",
    "vat-spolki ustal",
    "cit profil ustal",
    "bank rachunek dodaj",
    "faktury wystaw",
    "ksiegi dekret zakup",
    "srodki-trwale przyjmij",
    "ksiegi amortyzacja stawka",
    "srodki-trwale odpis",
    "rozliczenie status",
    "rozliczenie skrzynka",
    "rozliczenie pulpit",
    "rozliczenie domknij",
    "jpk nadwyzka-otwarcia",
    "jpk v7m",
)

def test_przebieg_przeszedl_wszystkie_ogniwa_z_kodem_zero(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Kryterium odbioru: JEDNA baza spółki przechodzi wszystkie
    ogniwa PO KOLEI, każde przez `main(argv)`.

    Kod wyjścia jest tu dowodem najsłabszym z możliwych i dlatego stoi
    osobno, przed asercjami z bazy: mówi wyłącznie, że polecenie nie
    odmówiło. Że zrobiło to, co miało zrobić, dowodzą testy niżej —
    wierszem w bazie, bajtem w `dane/eksport/` i walidacją XSD."""
    assert [o.nazwa for o in przebieg_cli.ogniwa] == list(_KOLEJNOSC_OGNIW)
    niezerowe = [(o.nazwa, o.kod, o.wyjscie) for o in przebieg_cli.ogniwa if o.kod != 0]
    assert niezerowe == [], (
        "Ogniwa przebiegu odbiorczego, które nie wyszły kodem 0: "
        f"{[(n, k) for n, k, _ in niezerowe]}"
    )

def test_ogniwo01_podmiot_zalozony_przez_cli_prowadzi_ksiegi_handlowe(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 1: `podmiot zaloz --forma sp_zoo` — z wiersza poleceń, a
    nie przez `inicjacja.zaloz_podmiot`.

    Przebieg usługowy wyżej woła procedurę wprost i przez to nie mierzy
    ani parsera, ani zapisu do rejestru podmiotów. Tu mierzy: dowodem
    jest `config.toml`, który program NAPRAWDĘ napisał, i to, że
    `prowadzi_ksiegi_handlowe` czyta z niego księgi rachunkowe."""
    assert przebieg_cli.plik_config.is_file()
    assert przebieg_cli.sciezka_bazy.is_file()
    cfg = core_config.wczytaj(sciezka_config=przebieg_cli.plik_config)
    assert ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg) is True
    assert cfg.firma_nip == _NIP_SPOLKI_CLI

def test_ogniwo02_okres_obrotowy_i_plan_kont_z_wiersza_polecen(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 2: `ksiegi okres otworz` + `ksiegi konto zasiej`.

    Bez okresu obrotowego spółka nie ma gdzie dekretować, a bez planu
    kont nie ma czym — dwa warunki wstępne całej reszty przebiegu."""
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    try:
        okresy = conn.execute(
            "SELECT nazwa, data_od, data_do FROM okres_obrotowy"
        ).fetchall()
        assert [tuple(w) for w in okresy] == [
            (str(_ROK_CLI), _START_CLI.isoformat(), _KONIEC_CLI.isoformat())
        ]
        assert int(conn.execute("SELECT COUNT(*) FROM konto").fetchone()[0]) > 0
    finally:
        conn.close()

def test_ogniwo03_kartoteka_cit_zapisana_z_wiersza_polecen(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 3: `cit profil ustal`.

    Kartoteka nie jest ozdobą przebiegu: to ona odpowiada, za które
    miesiące spółka płaci zaliczkę (`uslugi.cit.miesiace_zaliczek`, fix
    Bez niej „Zaliczka CIT" w Skrzynce byłaby datą z
    kalendarza, a nie zobowiązaniem TEJ spółki."""
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT status_podatnika, czestotliwosc_zaliczek FROM profil_cit"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("maly", "miesieczna")]

def test_ogniwo04_faktura_sprzedazy_daje_dekret_i_rejestr_bez_kpir(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 4: `faktury wystaw --termin` w torze ksiąg, tryb offline.

    Luka: do niej `faktury wystaw` na bazie spółki
    kończyło się WPISEM W KPiR. Dowód jest z bazy, bo skutek wpisu jest
    nieodwracalny inaczej niż przez storno — komunikat na ekranie nie
    mógłby go ani potwierdzić, ani wykluczyć."""
    ogniwo = przebieg_cli.ogniwo("faktury wystaw")
    assert ogniwo.kpir_wpis == 0
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    try:
        assert int(conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]) >= 1
        assert (
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM rejestr_vat_sprzedaz"
                ).fetchone()[0]
            )
            == 1
        )
    finally:
        conn.close()

def test_ogniwo04_katalog_eksportu_spolki_bez_artefaktow_kpir(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 4, druga strona: co po tym poleceniu leży w `dane/eksport/`.

    Luka i: tor ksiąg nie
    wołał `eksportuj_po_zmianie` w ogóle, więc katalog spółki był albo
    pusty, albo — po wcześniejszych wersjach — dostawał artefakty
    PODATKOWEJ księgi. Katalog mierzony jest ZARAZ po wystawieniu, przed
    czymkolwiek z toru środków trwałych: gdyby stał na końcu przebiegu,
    nie odróżniłby „eksport wpiął się w tor ksiąg" od „coś innego
    dopisało tam plik później".

    Lista nazw jest DOKŁADNA, nie prefiksowa: asercja
    `startswith` przepuściłaby plik dopisany obok."""
    zawartosc = przebieg_cli.eksport_po_fakturze
    assert zawartosc == (
        f"dziennik-{_START_CLI.isoformat()}_{_KONIEC_CLI.isoformat()}.csv",
        "dziennik-zdarzen.jsonl",
        f"obroty-salda-{_START_CLI.isoformat()}_{_KONIEC_CLI.isoformat()}"
        "-syntetycznie.csv",
        f"rejestr-vat-sprzedaz-{_ROK_CLI}.csv",
        f"rejestr-vat-zakup-{_ROK_CLI}.csv",
    ), f"katalog eksportu spółki po `faktury wystaw`: {zawartosc}"

    # I to samo powiedziane od strony toru KPiR — zapis wprost, żeby
    # regresja nazwana była z imienia, a nie tylko przez różnicę krotek.
    assert not [n for n in zawartosc if n.startswith("kpir-")]
    assert not [n for n in zawartosc if n in _PLIKI_TORU_KPIR]

def test_ogniwo05_dekret_zakupu_przez_cli_zasila_rejestr_vat_zakupu(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 5: `ksiegi dekret zakup` — droga z wychodzi z
    `__main__.py`, a nie tylko z pytest.

    Argumenty `--odliczenie` i `--srodek-trwaly` są OBOWIĄZKOWE
: faktura nie mówi, czy prawo do odliczenia jest pełne,
    a numer konta kosztu nie rozstrzyga, czy zakup dotyczy środka
    trwałego. Flaga wybiera parę kolumn JPK_V7M — K_40/K_41 (nabycie
    środka trwałego) zamiast K_42/K_43 — więc test pyta o kolumny, nie
    o samo istnienie wiersza."""
    ogniwo = przebieg_cli.ogniwo("ksiegi dekret zakup")
    assert ogniwo.kpir_wpis == 0
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
            (przebieg_cli.zakup_faktura_id,),
        ).fetchone()
    finally:
        conn.close()
    assert wiersz is not None, (
        "Faktura zakupu spółki przeszła przez `ksiegi dekret zakup`, ale nie "
        "weszła do rejestru VAT zakupu — deklaracja VAT nie wykaże podatku "
        "naliczonego, który księgi już widzą."
    )
    assert wiersz["srodek_trwaly"] == 1
    assert wiersz["k_40"] == "12000.00"
    assert wiersz["k_41"] == "2760.00"
    assert wiersz["k_42"] is None
    assert wiersz["k_43"] is None

def test_ogniwo06_odpis_amortyzacyjny_przez_cli_nie_dotyka_kpir(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 6: `srodki-trwale przyjmij` + `ksiegi amortyzacja stawka`
    + `srodki-trwale odpis`.

    Luka: do niej przycisk „Zaksięguj odpis" i to
    polecenie pisały spółce wprost do `kpir_wpis`.
    Kluczowa jest tu jedna asercja: `SELECT COUNT(*) FROM
    kpir_wpis` = 0 PO odpisie — i ona stoi niżej obok wiersza
    `odpis_amortyzacyjny`, bo sama pustka `kpir_wpis` byłaby też zgodna
    z „odpis w ogóle się nie zaksięgował"."""
    ogniwo = przebieg_cli.ogniwo("srodki-trwale odpis")
    assert ogniwo.kpir_wpis == 0
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    try:
        assert (
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE miesiac = ?",
                    (_MIESIAC_ODPISU_CLI,),
                ).fetchone()[0]
            )
            == 1
        )
        assert int(conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]) == 3
    finally:
        conn.close()

def test_ogniwo07_status_pokazuje_siedem_krokow_i_zaliczke_cit(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 7: `rozliczenie status` na bazie PO pełnym obiegu.

    Do wydruk pokazywał wyłącznie problemy, a pasek siedmiu
    kroków — który rysuje okno — nie miał odpowiednika w terminalu (to
    był rozjazd GUI/CLI, reguła twarda 4).

    Napisy „PIT-36L" i „Składka zdrowotna" NIE są tu zakazane w całości
    i to jest różnica wobec Skrzynki: trzeba wypisać je
    spółce jako zdania „nie dotyczy" z podstawą prawną, bo puste miejsce
    po karcie czytałoby się jak „program tego jeszcze nie policzył".
    Zakazane jest KWOTOWANIE ich spółce — stąd asercja per linia."""
    wyjscie = przebieg_cli.ogniwo("rozliczenie status").wyjscie
    numery = re.findall(r"^  (\d)\. (.+?): (.+)$", wyjscie, flags=re.MULTILINE)
    assert [n for n, _, _ in numery] == list("1234567"), (
        f"pasek kroków spółki w `rozliczenie status`: {numery}"
    )
    assert re.search(r"^  Zaliczka CIT: .+ zł$", wyjscie, flags=re.MULTILINE), (
        "krok 4 spółki ma nieść kartę „Zaliczka CIT” z kwotą"
    )
    for linia in wyjscie.splitlines():
        if "PIT-36L" in linia or "Składka zdrowotna" in linia:
            assert "nie dotyczy" in linia, (
                "podatek osoby fizycznej pokazany spółce inaczej niż zdaniem "
                f"„nie dotyczy”: {linia!r}"
            )
    # Spółka miesiąca nie ZAMYKA — domyka go miękko.
    assert "Można domknąć miesiąc:" in wyjscie
    assert "Można zamknąć miesiąc:" not in wyjscie

def test_ogniwo08_skrzynka_spolki_bez_pit_zus_i_jpk_pkpir(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 8: `rozliczenie skrzynka` — kryterium odbioru.

    Zero wystąpień „PIT-36L", „ZUS" i „JPK_PKPiR": to są zobowiązania
    OSOBY FIZYCZNEJ prowadzącej działalność. Pokazane spółce nie są
    drobną pomyłką napisu — właściciel widzi wtedy termin zapłaty
    czegoś, czego ta spółka nie ma prawa zapłacić.

    Dopisek „zlozenia dodaj" mierzony jest
    jako „co najmniej jeden", a nie „co najmniej dwa": na TEJ bazie
    otwarty jest jeden okres obrotowy i żaden się jeszcze nie skończył,
    a terminy roczne (CIT-8, sprawozdanie) liczą się po fixie 
    pkt 4 z ostatniego ZAKOŃCZONEGO okresu. Termin JPK_KR_PD ma datę z okresu.
    Liczba 2 z listy wymagałaby
    zamkniętego roku poprzedniego, czyli innego przebiegu."""
    wyjscie = przebieg_cli.ogniwo("rozliczenie skrzynka").wyjscie
    assert "PIT-36L" not in wyjscie
    assert "ZUS" not in wyjscie
    assert "JPK_PKPiR" not in wyjscie
    assert "Zaliczka CIT" in wyjscie
    # Przebieg zakłada rok z zegara. Profil VAT to miesięczny (JPK_V7M), więc JPK_KR_PD ma termin z datą.
    assert f"JPK_KR_PD za okres obrotowy „{_ROK_CLI}”" in wyjscie

@pytest.mark.parametrize(
    ("dzis", "oczekiwane"),
    [
        (date(2026, 12, 20), {date(2026, 12, 20), date(2026, 12, 21)}),
        (date(2026, 12, 21), {date(2026, 12, 21), date(2026, 12, 22)}),
        (date(2026, 12, 22), {date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)}),
    ],
)
def test_wydruk_skrzynki_czyta_etykiety_wzgledne_wzgledem_dnia_wydruku(dzis, oczekiwane):
    wydruk = (
        "    termin:  21.12.2026\n"
        "    termin:  Dziś\n"
        "    termin:  Jutro\n"
        "    termin:  Po terminie od wczoraj\n"
        "    termin:  Po terminie od 3 dni\n"
    )
    assert terminy_z_wydruku_skrzynki(wydruk, dzis) == oczekiwane


def test_wydruk_skrzynki_nieznana_etykieta_to_blad():
    with pytest.raises(AssertionError, match="nieznana etykieta"):
        terminy_z_wydruku_skrzynki("    termin:  wkrótce\n", date(2026, 12, 21))


def test_ogniwo09_pulpit_niesie_te_same_terminy_co_skrzynka(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 9: `rozliczenie pulpit --rok` obok Skrzynki z ogniwa 8.

    Pulpit i Skrzynka to dwa ekrany, ale JEDNO źródło terminów
    Rozjazd
    między nimi jest gorszy niż brak jednego z nich: właściciel dostaje
    dwie różne odpowiedzi na to samo pytanie i nie ma jak rozstrzygnąć,
    która jest prawdziwa. Porównanie idzie po DATACH z obu wydruków, bo
    formaty są różne (ISO na Pulpicie, w Skrzynce datę albo „Dziś"/„Jutro") — więc
    równość napisów niczego by nie dowiodła.

    Nagłówek listy miesięcy brzmi „Miesiące bez dekretów", nie „bez
    wpisów": spółka nie prowadzi księgi wpisów."""
    pulpit = przebieg_cli.ogniwo("rozliczenie pulpit").wyjscie
    skrzynka = przebieg_cli.ogniwo("rozliczenie skrzynka").wyjscie

    terminy_pulpitu = {
        date.fromisoformat(d)
        for d in re.findall(r"^  (\d{4}-\d{2}-\d{2})  ", pulpit, flags=re.MULTILINE)
    }
    # Pozycja „... stawki podatkowe na NASTĘPNY rok" (źródło „Stawki na
    # nowy rok") ma termin 1 stycznia, ale to nie jest termin PODMIOTU —
    # to data, od której program przestaje znać stawki. Pulpit celowo jej
    # nie niesie (sama Skrzynka ją pokazuje), więc przy porównaniu ją
    # pomijamy; reszta terminów Skrzynki ma się zgadzać co do jednej.
    terminy_skrzynki = terminy_skrzynki_do_pulpitu(skrzynka, przebieg_cli.dzis)
    assert terminy_pulpitu, f"Pulpit spółki bez ani jednego terminu:\n{pulpit}"
    # Równość dwóch pustych zbiorów nic nie dowodzi, więc Skrzynka też musi mieć termin.
    assert terminy_skrzynki, f"Skrzynka spółki bez ani jednego terminu:\n{skrzynka}"
    assert terminy_pulpitu == terminy_skrzynki, (
        "Pulpit i Skrzynka spółki pokazują RÓŻNE terminy — "
        f"Pulpit {sorted(terminy_pulpitu)}, Skrzynka {sorted(terminy_skrzynki)}"
    )

    assert "Miesiące bez dekretów" in pulpit
    assert "Miesiące bez wpisów" not in pulpit
    # Miesiąc faktury sprzedaży ma dekret, więc nie ma prawa stać na
    # liście miesięcy bez dekretów.
    bez_dekretow = re.search(
        r"^Miesiące bez dekretów \(\d+\):\n((?:  \d{4}-\d{2}\n)*)",
        pulpit,
        flags=re.MULTILINE,
    )
    assert bez_dekretow is not None
    assert _OKRES_CLI not in bez_dekretow.group(1).split()

def test_ogniwo10_domkniecie_miesiaca_zostawia_slad_w_dzienniku(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 10: `rozliczenie domknij`.

    Domknięcie miesiąca spółki jest MIĘKKIE: nie stawia pieczęci i nie
    blokuje dopisania dekretu, więc jedynym jego trwałym skutkiem jest
    ślad w dzienniku zdarzeń. Dowodem jest ten wiersz, a nie zdanie na
    ekranie — bo zdanie na ekranie mówi dokładnie to samo także wtedy,
    gdy zapis nie doszedł (reguła twarda 3)."""
    ogniwo = przebieg_cli.ogniwo("rozliczenie domknij")
    assert ogniwo.kpir_wpis == 0
    conn = db.polacz(przebieg_cli.sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT encja, dane_po FROM dziennik_zdarzen WHERE operacja = ?",
            (uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA,),
        ).fetchall()
    finally:
        conn.close()
    assert len(wiersze) == 1, (
        "Domknięcie miesiąca ma zostawić DOKŁADNIE jeden ślad w dzienniku "
        f"zdarzeń; znaleziono {len(wiersze)}"
    )
    encja, dane_po = wiersze[0]
    assert encja == "rozliczenie_miesiaca"
    assert _OKRES_CLI in str(dane_po), (
        "Ślad domknięcia nie niesie okresu, którego dotyczy — wpis bez "
        f"miesiąca nie mówi, co domknięto: {dane_po!r}"
    )

def test_ogniwo11_jpk_v7m_zbudowany_z_bazy_i_waliduje_sie_xsd(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Ogniwo 11: `jpk v7m --okres` — BUDOWA pliku, nie wysyłka.

    Wysyłka uderza w e-bramkę Ministerstwa i ma własny, odznaczony
    marker (`src/tests/POMINIETE.md`); przebieg odbiorczy jedzie offline
    i kończy się na pliku. Walidacja wobec PRAWDZIWEJ schemy leżącej w
    repo, a nie wobec własnego wyobrażenia o strukturze — i wobec gałęzi
    `OsobaNiefizyczna`, bo `xsd:choice` znaczy JEDNA z dwóch, więc
    nieobecność `OsobaFizyczna` waży tu tyle samo, co obecność drugiej."""
    wyjscie = przebieg_cli.ogniwo("jpk v7m").wyjscie
    dopasowanie = re.search(r"^JPK_V7M za .+ zapisany: (.+)$", wyjscie, re.MULTILINE)
    assert dopasowanie is not None, f"`jpk v7m` nie podał ścieżki pliku:\n{wyjscie}"
    sciezka = Path(dopasowanie.group(1).strip())
    assert sciezka.is_file(), f"program zapowiedział plik {sciezka}, którego nie ma"

    xml = sciezka.read_bytes()
    walidator = WalidatorXSD(
        core_config.SCHEMATY_XSD_DOMYSLNE / "JPK_V7M(3)_schemat.xsd"
    )
    assert walidator.waliduj(xml).ok is True
    assert b"<OsobaNiefizyczna>" in xml
    assert b"<OsobaFizyczna>" not in xml
    assert _NIP_SPOLKI_CLI.encode("ascii") in xml
    # Faktura przebiegu to `--pozycja "Usługa testowa:1:szt:1000.00:23"`: K_19 = 1000,00, K_20 = 230,00,
    # podatek należny 230,00. Pusty SprzedazWiersz też przechodzi XSD, więc kwoty muszą być sprawdzone.
    assert xml.count(b"<SprzedazWiersz>") == 1
    assert b"<K_19>1000.00</K_19>" in xml
    assert b"<K_20>230.00</K_20>" in xml
    assert b"<PodatekNalezny>230.00</PodatekNalezny>" in xml

def test_przebieg_nie_dopisal_ani_jednego_wiersza_do_kpir(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Kryterium przekrojowe: `kpir_wpis` = 0 przez CAŁY przebieg, a nie
    tylko na jego końcu.

    Pomiar na końcu przepuściłby wpis dopisany w środku i wycofany
    później — a wpis w podatkowej księdze przychodów i rozchodów u
    podmiotu, który tej księgi nie prowadzi, jest zdarzeniem samym w
    sobie, niezależnie od tego, czy przetrwał do końca biegu. Stąd
    licznik zdejmowany PO KAŻDYM ogniwie (`OgniwoCli.kpir_wpis`)."""
    zmierzone = [o for o in przebieg_cli.ogniwa if o.kpir_wpis is not None]
    niepuste = [(o.nazwa, o.kpir_wpis) for o in zmierzone if o.kpir_wpis != 0]
    assert niepuste == [], (
        "Ogniwa, po których w `kpir_wpis` spółki stał wiersz: " f"{niepuste}"
    )
    # Zmierzone są WSZYSTKIE ogniwa łącznie z pierwszym: `podmiot zaloz`
    # zostawia po sobie bazę już zmigrowaną, więc `kpir_wpis` da się w niej
    # policzyć od razu. Asercja na liczbę stoi tu po to, żeby pusta lista
    # `niepuste` wyżej nie mogła znaczyć „nic nie zmierzono".
    assert len(zmierzone) == len(_KOLEJNOSC_OGNIW)

def test_zadne_ogniwo_przebiegu_nie_wypisalo_sladu_stosu(
    przebieg_cli: PrzebiegCli,
) -> None:
    """Odmowa programu jest zdaniem, nie śladem stosu — i to dotyczy
    całego przebiegu, nie pojedynczego polecenia.

    Test pilnuje obu stron naraz: żadne ogniwo nie wypisało `Traceback`
    ANI napisu `BŁĄD:`. Drugie bez pierwszego przepuściłoby wyjątek na
    wierzch, pierwsze bez drugiego — ciche polecenie, które odmówiło
    grzecznie w środku przebiegu odbiorczego."""
    ze_sladem = [o.nazwa for o in przebieg_cli.ogniwa if "Traceback" in o.wyjscie]
    assert ze_sladem == []
    z_bledem = [
        (o.nazwa, o.wyjscie) for o in przebieg_cli.ogniwa if "BŁĄD" in o.wyjscie
    ]
    assert [n for n, _ in z_bledem] == [], f"{z_bledem}"
