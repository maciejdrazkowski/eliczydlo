"""Straż w czasie wykonania: żaden zapis nie wymyka się transakcji.

Reguła 1 w `test_architektura.py` jest statyczna — czyta drzewo składni
i widzi wywołania, które da się rozwiązać z importów. Nie zobaczy zapisu
zrobionego surowym SQL-em ani wywołania przez zmienną. Ten moduł domyka
tę lukę z drugiej strony: podstawia połączenie, które przy KAŻDYM
`INSERT`/`UPDATE`/`DELETE` sprawdza, czy jest otwarty blok
`core.transakcja.transakcja`, i przepuszcza przez nie prawdziwe
operacje z warstwy `uslugi/`.

Inwariant, którego pilnuje: po warstwa domenowa nie commituje
sama, więc zapis wykonany poza transakcją zostaje zatwierdzony
natychmiast i osobno (`isolation_level=None`). Taki zapis przeżyłby
wycofanie reszty operacji — czyli dokładnie ten stan pośredni, który 
miał zlikwidować.

Druga część tej samej straży pilnuje, KTO mutuje: każdy zapis musi
mieć na stosie wywołań ramkę z `eliczydlo/uslugi/`. Reguła 1 w
`test_architektura.py` twierdzi to samo statycznie, ale widzi wyłącznie
wywołania dające się rozwiązać z importów — nie zobaczy wywołania przez
zmienną, przez `getattr` ani przez adapter zbudowany w czasie działania.

Wyjęte spod straży są wyłącznie migracje (`core/db.py`) — one budują
schemat, zanim jakakolwiek transakcja domenowa ma prawo istnieć."""

from __future__ import annotations

import inspect
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import aktywna, transakcja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_place_lista import PESEL_ZLECENIUSZ, _lista, _stopa, _umowa

_MUTUJACY = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)


class ZapisPozaTransakcjaError(AssertionError):
    """Zapis wykonany bez otwartego bloku `transakcja`."""


class MutacjaPozaUslugamiError(AssertionError):
    """Zapis wykonany bez ramki `uslugi/` na stosie wywołań."""


#: Ścieżka pliku warstwy usług, rozpoznawana po dwóch KOLEJNYCH członach
#: — sam człon "uslugi" byłby zbyt luźny (złapałby dowolny katalog o tej
#: nazwie), a ścieżka bezwzględna byłaby związana z tym repozytorium.
_CZLONY_USLUG = ("eliczydlo", "uslugi")


def _wolane_z_uslug() -> bool:
    """Czy gdziekolwiek na stosie stoi ramka z `eliczydlo/uslugi/`.

    Sprawdzana jest OBECNOŚĆ ramki, nie jej bezpośredniość: warstwa
    usług woła moduł domenowy, a ten dopiero wykonuje SQL — wymaganie
    ramki bezpośredniej zabroniłoby dokładnie tego, co jest poprawne.
    """
    for ramka in inspect.stack():
        czlony = Path(ramka.filename).parts
        for i in range(len(czlony) - 1):
            if czlony[i : i + 2] == _CZLONY_USLUG:
                return True
    return False


class _PolaczenieStraz(sqlite3.Connection):
    """Połączenie, które nie pozwala zapisać niczego poza transakcją.

    `migracje_wolno` jest podnoszone na czas `db.migruj` i zasiewu danych
    startowych testu (`_zasiej`) — schemat i dane wzorcowe powstają,
    zanim testowana ścieżka ma prawo cokolwiek zapisać."""

    migracje_wolno = False

    def execute(self, sql, *args, **kwargs):  # type: ignore[override]
        self._sprawdz(sql)
        return super().execute(sql, *args, **kwargs)

    def executemany(self, sql, *args, **kwargs):  # type: ignore[override]
        self._sprawdz(sql)
        return super().executemany(sql, *args, **kwargs)

    def _sprawdz(self, sql: object) -> None:
        if self.migracje_wolno or not isinstance(sql, str):
            return
        if not _MUTUJACY.match(sql):
            return
        if not aktywna(self):
            raise ZapisPozaTransakcjaError(
                "Zapis wykonany poza blokiem `core.transakcja.transakcja()`:\n"
                f"    {sql.strip().splitlines()[0]}\n"
                "Bez transakcji ten zapis zatwierdza się natychmiast i osobno, "
                "więc przeżyje wycofanie reszty operacji."
            )
        if not _wolane_z_uslug():
            raise MutacjaPozaUslugamiError(
                "Zapis bez ramki `eliczydlo/uslugi/` na stosie:\n"
                f"    {sql.strip().splitlines()[0]}\n"
                "Operację biznesową składa warstwa usług — zapis wykonany "
                "z pominięciem jej trafia do bazy bez reszty operacji, "
                "która miała mu towarzyszyć."
            )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = sqlite3.connect(
        tmp_path / "straz.db", factory=_PolaczenieStraz, isolation_level=None
    )
    polaczenie.execute("PRAGMA foreign_keys = ON")
    polaczenie.execute("PRAGMA busy_timeout = 5000")
    polaczenie.migracje_wolno = True
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    polaczenie.migracje_wolno = False
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_straz_lapie_zapis_poza_transakcja(conn):
    """Najpierw dowód, że straż w ogóle działa — bez tego wszystkie
    testy niżej przechodziłyby także na zepsutym kodzie."""
    conn.migracje_wolno = True
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.migracje_wolno = False

    with pytest.raises(ZapisPozaTransakcjaError, match="poza blokiem"):
        conn.execute("INSERT INTO t VALUES (1)")


def test_straz_lapie_mutacje_z_pominieciem_uslug(cfg, conn):
    """Drugi dowód działania straży: poprawna transakcja, poprawny
    moduł domenowy — i mimo to odmowa, bo nikt z `uslugi/` tego nie
    zlecił.

    To jest właśnie obejście, którego reguła statyczna może nie
    zobaczyć: wywołanie przez zmienną zamiast przez zaimportowaną
    nazwę."""
    zaksieguj = getattr(kpir_model, "zapisz_remanent_poczatkowy")
    with pytest.raises(MutacjaPozaUslugamiError, match="uslugi"):
        with transakcja(conn):
            zaksieguj(
                conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
            )


def test_remanent_poczatkowy_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )


def test_zaksiegowanie_przychodu_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
        kontekst=kontekst,
    )


def test_srodek_trwaly_i_odpis_nie_wymykaja_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        nazwa="Laptop",
        kst="487",
        data_przyjecia=date(2026, 8, 1),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.30"),
        kontekst=kontekst,
    )
    # Środek przyjęty 2026-08-01 ma pierwszą ratę za WRZESIEŃ — art. 22h
    # ust. 1 pkt 1 ustawy o PIT liczy od miesiąca następującego po
    # wprowadzeniu do ewidencji.
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, wynik.srodek_trwaly_id, "2026-09", kontekst=kontekst
    )


def test_zamkniecie_miesiaca_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-07", kontekst=kontekst)


def test_wplaty_nie_wymykaja_sie_transakcji(cfg, conn, kontekst):
    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        rodzaj="skladka_zdrowotna",
        data_tekst="2026-08-20",
        okres="2026-07",
        kwota_tekst="432,54",
        kontekst=kontekst,
    )
    uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst)


def test_zbycie_skladnika_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        nazwa="Laptop",
        kst="487",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.30"),
        kontekst=kontekst,
    )
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, wynik.srodek_trwaly_id, "2026-08", kontekst=kontekst
    )
    # Zbycie zapisuje naraz w trzech tabelach: `kpir_wpis`,
    # `wylaczenie_ze_skladki` i `srodek_trwaly`. Rozdzielenie ich na
    # osobne transakcje dawałoby stan, w którym składnik jest zbyty, a
    # kwota kosztu nie weszła do księgi — albo odwrotnie.
    wynik_zbycia = uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        wynik.srodek_trwaly_id,
        kontekst=kontekst,
        data_zbycia=date(2026, 8, 25),
        przyczyna="S",
        dokument="Umowa sprzedaży",
        przychod=Decimal("4000"),
    )
    assert wynik_zbycia.zbycie.wylaczenie_id is not None


# --- główne ścieżki zapisu poza KPiR i wpłatami ----------------------------


def _zasiej(conn: _PolaczenieStraz, zasiew) -> None:
    """Dane startowe testu (rachunek własny) wstawiane surowym SQL-em.

    Straż jest na czas zasiewu wyłączona, tak jak na czas migracji. Badana
    ścieżka tej furtki nie używa: wszystko, co ona zapisuje, idzie przez usługi."""
    conn.migracje_wolno = True
    try:
        zasiew(conn)
    finally:
        conn.migracje_wolno = False


def _cfg_lista(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


def test_lista_plac_nie_wymyka_sie_transakcji(tmp_path, conn, kontekst):
    cfg = _cfg_lista(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="200,00",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-20", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="200,00", godziny_tekst="4",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    # Jedna pozycja, dodana i zatwierdzona w usłudze, jest w tabeli.
    assert conn.execute(
        "SELECT COUNT(*) FROM pozycja_listy_plac WHERE lista_plac_id = ?", (lista_id,)
    ).fetchone()[0] == 1


def _cfg_bank(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "bank_csv": {
                "kolumna_data_waluty": "Data",
                "kolumna_opis": "Opis",
                "kolumna_kwota_wplyw": "Uznanie",
                "kolumna_kwota_wyplyw": "Obciazenie",
            },
        },
    )


def test_import_csv_banku_nie_wymyka_sie_transakcji(tmp_path, conn, kontekst):
    cfg = _cfg_bank(tmp_path)
    plik = tmp_path / "wyciag.csv"
    plik.write_text(
        "Data;Opis;Uznanie;Obciazenie\n2026-09-01;Wplata;1000,00;\n2026-09-02;Wyplata;;250,00\n",
        encoding="utf-8",
    )
    wynik = uslugi_bank.importuj_csv_i_eksportuj(
        cfg, conn, plik, kontekst=kontekst, rachunek_wlasny="PL61109010140000071219812874"
    )
    # Dwa wiersze wyciągu: jeden wpływ i jeden wypływ.
    assert len(wynik.zaimportowane) == 2
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


_NABYWCA_NIP = "1111111111"


def _cfg_faktury(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "kowalski.example Jan Kowalski", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
            "jpk": {},
        },
    )


def _biala_lista(request: httpx.Request) -> httpx.Response:
    if "/api/search/nip/" not in request.url.path:
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {request.url.path}")
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "STRAZ-BL-1",
                "requestDateTime": "2026-08-25T09:00:00",
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                },
            }
        },
    )


def _zbuduj_dane_faktury(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


def test_wystawienie_faktury_nie_wymyka_sie_transakcji(tmp_path, conn, kontekst):
    cfg = _cfg_faktury(tmp_path)
    _zasiej(conn, wstaw_rachunek_wlasny_domyslny)
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"), kontekst=kontekst
    )
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane_faktury,
            kontekst=kontekst,
            rok=2026,
            nabywca_nip=_NABYWCA_NIP,
            tryb="offline",
            http=klient_bl,
        )
    assert int(wynik.wystawienie.faktura_id) > 0
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1
