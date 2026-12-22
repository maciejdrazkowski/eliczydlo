"""Domknięcie księgowania po ponowieniu wysyłki szkicu z zamkniętą próbą (K-3).

Ponowienie (`faktury.wystaw.ponow_wysylke_zapisanej`) wysyła ten sam XML i zostawia księgi nietknięte. Przy JDG
brakuje wtedy wpisu KPiR i wiersza rejestru VAT, a `faktury dokoncz-ksiegowanie` je dopisuje bez ponownej wysyłki.
Plan cykliczny w `wystawiana` po przyjęciu domyka `faktury plan wznow` (bez wysyłki), a ponowienie to wskazuje
w wyniku. KSeF jest atrapą: uwierzytelnienie i wysyłka podstawione, sieci nie ma.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import fa3 as faktury_fa3
from eliczydlo.faktury import kartoteka as fak_kartoteka
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kontrahenci import bialalista
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_uslugi_ksiegi_dokumenty import _TERMIN, spolka

_NR_KSEF = "1122003017-260825-ABCDEF123456-01"


class _ProcesZabityWTrakcieZadania(RuntimeError):
    """Atrapa za zerwane połączenie po zapisie zamiaru wysyłki, przed poznaniem wyniku."""


@pytest.fixture(autouse=True)
def _biala_lista_bez_sieci(monkeypatch: pytest.MonkeyPatch) -> None:
    def _bez_zapytania(nip: str, na_dzien: date, client: object = None):
        return bialalista.WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=na_dzien,
            znaleziony=False,
            status_vat=None,
            nazwa=None,
            adres=None,
            rachunki=(),
            blad="test offline",
        )

    monkeypatch.setattr(bialalista, "sprawdz", _bez_zapytania)


@pytest.fixture(autouse=True)
def _zegar(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zegar programu stoi na jednym dniu, żeby numer i miesiąc KPiR były stałe."""
    rzeczywisty = datetime

    class _Zegar(type):
        @classmethod
        def now(cls, tz=None):
            return rzeczywisty(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(faktury_fa3, "datetime", _Zegar)


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "baza.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Bez remanentu początkowego KPiR nie przyjmuje przychodu, a ponowienie sprawdza to przed wysyłką.
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def wysylki(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Pierwsze żądanie wysyłki pada zerwaniem, kolejne przyjmuje KSeF."""
    zapisane: list[bytes] = []
    monkeypatch.setattr(
        ksef_auth, "uwierzytelnij", lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=())
    )

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        zapisane.append(xml_bytes)
        if len(zapisane) == 1:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="SESJA-1", nr_ksef=_NR_KSEF, upo_ref=None, upo_xml=None, status_kod=200, status_opis="OK"
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", _wyslij)
    return zapisane


def _dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        # FA(3) wymaga odpowiedzi na JST i GV przy każdej fakturze: brak odpowiedzi to odmowa, nie domyślne nie.
        jst=False,
        gv=False,
        pozycje=(PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),),
    )


def _szkic_z_zamknieta_proba(cfg: Konfiguracja, conn) -> int:
    """Pierwsza wysyłka pada bez wyniku, człowiek zamyka próbę jako nie doszła. Zwraca id faktury."""
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(
            cfg, conn, _dane, rok=2026, nabywca_nip="1111111111", tryb="online", srodowisko="test"
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    return int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])


def _liczba(conn, zapytanie: str, *parametry) -> int:
    return conn.execute(zapytanie, parametry).fetchone()[0]


def test_jdg_po_ponowieniu_dokoncz_dopisuje_kpir_i_vat_bez_drugiej_wysylki(cfg, conn, wysylki):
    faktura_id = _szkic_z_zamknieta_proba(cfg, conn)
    # Szkic przyjęty ponowieniem nie ma wpisu KPiR ani wiersza rejestru VAT: domknięcie ma co dopisać.
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 0

    uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0]

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert wynik.kpir_wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 1

    # Drugie domknięcie nic nie dopisuje i nie wysyła.
    with pytest.raises(FakturyError) as drugie:
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert drugie.value.kod == "faktury.brak_niedokonczonego_ksiegowania"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 1
    assert len(wysylki) == 2


def test_plan_cykliczny_w_wystawianie_zglasza_wznowienie_i_wznowienie_nie_wysyla(cfg, conn, wysylki):
    faktura_id = _szkic_z_zamknieta_proba(cfg, conn)
    szablon_id = fak_kartoteka.dodaj_szablon(
        conn,
        nazwa="Usługa okresowa ponowienia",
        nabywca_nip="1111111111",
        nabywca_nazwa="Gmina Testowa",
        nabywca_adres_l1="ul. Urzędowa 5",
        nabywca_adres_l2="00-002 Testowo",
        tryb_vat="zwolniony_113",
        miejsce_wystawienia="Warszawa",
        sprzedawca_adres_l1="ul. Testowa 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        termin_platnosci_dni=14,
        pozycje=[{"nazwa": "Usługa", "ilosc": "1", "jm": "szt", "cena_netto": "500.00", "stawka_vat": "zw", "zalacznik_15": False}],
        gtu="",
        tp=False,
        usluga_budowlana=False,
        usluga_art19a_5pkt4=False,
        usluga_okresowa=True,
        co_ile_miesiecy=1,
        dzien_wystawienia=25,
        od=date(2026, 8, 25),
        # Odpowiedzi JST i GV są wymagane: „nie” bez podmiotu to odpowiedź, a brak odpowiedzi to odmowa.
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
    )
    plan_id = fak_kartoteka.wstaw_plan(
        conn,
        zrodlo="cykliczna",
        szablon_id=szablon_id,
        numer_zrodlowy=None,
        termin=date(2026, 8, 25),
        nabywca_nip="1111111111",
        pola={},
        pozycje=[{"nazwa": "Usługa", "ilosc": "1", "jm": "szt", "cena_netto": "500.00", "stawka_vat": "zw", "zalacznik_15": False}],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )
    # Plan przeszedł do `wystawiana` przed wysyłką: tak zostawia go przerwane wystawienie z planu.
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, "
        "zaktualizowano_ts = '2026-08-25T07:00:00Z' WHERE id = ?",
        (faktura_id, plan_id),
    )
    conn.commit()

    wynik = uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert wynik.plan_do_wznowienia == plan_id
    assert len(wysylki) == 2

    wznowienie = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst_testowy())
    assert wznowienie.stan == "wystawiona"
    assert conn.execute("SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()[0] == "wystawiona"
    assert len(wysylki) == 2, "wznowienie planu nie wysyła faktury ponownie"


def test_spolka_po_ponowieniu_dekretacja_zasila_dekret_i_vat_bez_kpir(spolka, monkeypatch, wysylki):
    """Tor spółki: spółka nie pisze do KPiR. Po ponowieniu domyka ją `dokoncz_dekretacje`: dekret i wiersz rejestru VAT."""
    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(conn)
    rzeczywisty = datetime

    class _Zegar2027(type):
        @classmethod
        def now(cls, tz=None):
            return rzeczywisty(2027, 3, 1, 10, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(faktury_fa3, "datetime", _Zegar2027)

    def _dane_spolka(numer: str) -> DaneFaktury:
        return DaneFaktury(
            numer=numer,
            data_wystawienia=date(2027, 3, 1),
            data_sprzedazy=date(2027, 3, 1),
            miejsce_wystawienia="Warszawa",
            sprzedawca=Podmiot(nip="1122003017", nazwa="Testowa sp. z o.o.", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
            nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
            tryb_vat="zwolniony_113",
            jst=False,
            gv=False,
            pozycje=(PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),),
        )

    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(
            cfg, conn, _dane_spolka, rok=2027, nabywca_nip="1111111111", tryb="online", srodowisko="test"
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    faktura_id = int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])

    uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())
    assert len(wysylki) == 2 and wysylki[1] == wysylki[0]
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 0
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == 0

    wynik = ksiegi_dokumenty.dokoncz_dekretacje(cfg, conn, faktura_id, kontekst=kontekst_testowy(), termin=_TERMIN)
    assert wynik.dekret_id is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM dekret") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura_id) == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", faktura_id) == 0
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []
    assert len(wysylki) == 2, "dekretacja nie wysyła faktury ponownie"
