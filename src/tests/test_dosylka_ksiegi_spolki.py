"""Dosyłka faktur offline w księgach spółki: ZAL i ROZ są wysyłane, a odrzucenie zdejmuje ujęcie.

Ręcznie, ZAL 1230,00 zł brutto (netto 1000,00, VAT 230,00): wpłata Wn 130 1230 / Ma 201 1230, faktura ZAL
Wn 201 230 / Ma 221 230. Po odrzuceniu i storno obu dekretów saldo (Wn minus Ma) kont 130, 201, 221 i 700
wraca do zera. Bez poprawki dosyłka pomijała te faktury albo nie zdejmowała pomocniczego dekretu, więc testy są czerwone.
"""

from __future__ import annotations

import itertools
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError, KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import osoba
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_ZAPLATA = date(2027, 3, 20)
_DOSTAWA = date(2027, 4, 5)
_TERMIN = date(2027, 4, 20)
_NIP_ODBIORCY = "1111111111"

_SPRZEDAWCA = Podmiot(nip=NIP_TESTOWY, nazwa="Testowa sp. z o.o.", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")
_NABYWCA = Podmiot(nip=_NIP_ODBIORCY, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
_POZYCJE = (
    PozycjaFaktury(nazwa="Usługa testowa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
)


@pytest.fixture
def spolka(tmp_path: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Spółka z o.o. z okresem obrotowym 2027 i zasianym planem kont, jak w `test_zaliczki_spolka.py`."""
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
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank", wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    yield cfg, conn
    conn.close()


def _zal(numer: str, kwota_zaplaty: str) -> DaneFaktury:
    return DaneFaktury(
        numer=numer,
        data_wystawienia=_ZAPLATA,
        data_sprzedazy=_ZAPLATA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal(kwota_zaplaty), stawka="23", data_otrzymania=_ZAPLATA),
    )


def _roz(numer: str, zaliczki: tuple[ZaliczkaRozliczana, ...]) -> DaneFaktury:
    return DaneFaktury(
        numer=numer,
        data_wystawienia=_DOSTAWA,
        data_sprzedazy=_DOSTAWA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
        rozliczone_zaliczki=zaliczki,
    )


class _Wynik:
    """Atrapa wyniku wysyłki z KSeF (`ksef.wyslij.WynikWysylki`): przyjęta z numerem albo odrzucona."""

    session_ref = "SESJA-SPOLKA"
    upo_ref = None
    upo_xml = None

    def __init__(self, nr_ksef: str | None, *, odrzucona: bool = False) -> None:
        self.nr_ksef = nr_ksef
        self.przyjeta = not odrzucona
        self.odrzucona = odrzucona
        self.powod_odrzucenia = "Faktura odrzucona w teście" if odrzucona else None


def _podstaw_ksef(monkeypatch, wyslij) -> None:
    """Prawdziwa sesja z tokenem ważnym w przyszłości; uwierzytelnienie i wysyłka są atrapami."""
    wazny = datetime.now(timezone.utc) + timedelta(hours=1)
    sesja = ksef_auth.SesjaKSeF(
        access_token=ksef_auth.TokenSesyjny("ACCESS", wazny),
        refresh_token=ksef_auth.TokenSesyjny("REFRESH", wazny),
    )
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: sesja)
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", wyslij)


def _przyjmuj_kolejno():
    numery = (f"SPOLKA-KSEF-{n:04d}" for n in itertools.count(1))
    return lambda *a, **k: _Wynik(next(numery))


def _obroty(conn: sqlite3.Connection, konto: str) -> tuple[Decimal, Decimal]:
    """(suma Wn, suma Ma) konta w złotych; kwota w tabeli `zapis` jest w groszach."""
    wn, ma = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze END), 0), "
        "COALESCE(SUM(CASE WHEN strona = 'Ma' THEN kwota_grosze END), 0) "
        "FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()
    return Decimal(wn) / Decimal(100), Decimal(ma) / Decimal(100)


def _wystaw_zal(cfg: Konfiguracja, conn: sqlite3.Connection):
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, "1230.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
    )


def _scalar(conn: sqlite3.Connection, zapytanie: str, *parametry) -> int:
    return conn.execute(zapytanie, parametry).fetchone()[0]


def test_zal_offline_jest_wysylana_i_przyjeta(spolka, monkeypatch):
    """Spółka: faktura ZAL offline idzie do KSeF i dostaje status 'przyjeta'. Bez poprawki dosyłka
    pomijała ją przy każdym braku storna, więc status zostawał 'offline' i test jest czerwony."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn)
    _podstaw_ksef(monkeypatch, _przyjmuj_kolejno())

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["przyjeta"]
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'przyjeta'",
                   zal.wystawienie.faktura_id) == 1


def test_roz_offline_jest_wysylana_po_zal(spolka, monkeypatch):
    """ROZ offline (z rozliczeniem zaliczki) idzie do KSeF razem z ZAL i dostaje 'przyjeta'.
    Bez poprawki ROZ z dekretem pomocniczym był pomijany z powodem."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn)
    zal_id = zal.wystawienie.faktura_id

    def zbuduj_roz(numer: str) -> DaneFaktury:
        return _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,)))

    ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        zbuduj_roz,
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
    )
    _podstaw_ksef(monkeypatch, _przyjmuj_kolejno())

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["przyjeta", "przyjeta"]


def test_odrzucony_zal_zdejmuje_dekret_glowny_i_pomocniczy(spolka, monkeypatch):
    """KSeF odrzuca ZAL przy dosyłce. Storno zdejmuje dekret główny i pomocniczy wpłaty, a wiersz rejestru
    VAT znika. Ręcznie: saldo (Wn minus Ma) kont 130, 201 i 221 wraca do zera, bo wpłata i ZAL mają swoje storna.
    Bez poprawki pomocniczy dekret zostawał, więc saldo 130 i 201 nie wracało do zera."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn)
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    assert pozycje[0].dosylka.storno_nieudane is None
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'",
                   zal.wystawienie.faktura_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 2
    for konto in ("130", "201", "221", "700"):
        wn, ma = _obroty(conn, konto)
        assert wn == ma, f"saldo konta {konto} po odrzuceniu ZAL nie wraca do zera"
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
                   zal.wystawienie.faktura_id) == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_storno_odrzuconej_nieudane'") == 0


def test_nieudany_storno_zostawia_odrzucenie_i_pozycje_w_skrzynce(spolka, monkeypatch):
    """Storno pomocniczego dekretu nie wychodzi (tu atrapą wyjątku, jak zamknięty okres). Odrzucenie i tak
    zapisuje się (status 'odrzucona'), a dekret główny wraca do stanu sprzed storna, bo storno idzie w całości
    albo wcale. Powód trafia do wyniku i dziennika, a Skrzynka pokazuje ujęcie wysokiej wagi.
    Bez poprawki wyjątek z storna cofał status odrzucenia, więc test jest czerwony."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn)
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))

    def zamkniety_okres(*args, **kwargs):
        raise KsiegiError("Test: zamknięty okres, storno pomocniczego nie wchodzi.")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_pomocniczy", zamkniety_okres)

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    powod = pozycje[0].dosylka.storno_nieudane
    assert powod is not None and "zamknięty okres" in powod
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'",
                   zal.wystawienie.faktura_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
                   zal.wystawienie.faktura_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_storno_odrzuconej_nieudane'") == 1
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(conn)] == [
        f"odrzucona-w-ksiegach:{zal.wystawienie.faktura_id}"
    ]


def test_blad_dowodu_przy_stornie_nie_zatrzymuje_partii(spolka, monkeypatch):
    """FakturyError z `_dowod_faktury` przy stornie odrzuconej faktury (tu atrapa: brak wiersza dokumentu) nie
    przerywa dosyłki. Pierwsza faktura dostaje 'odrzucona' z powodem w wyniku, druga w tej samej partii idzie do
    KSeF i zostaje 'przyjeta'. Bez poprawki wyjątek zatrzymywał partię, więc test jest czerwony."""
    cfg, conn = spolka
    pierwsza = _wystaw_zal(cfg, conn).wystawienie.faktura_id
    druga = _wystaw_zal(cfg, conn).wystawienie.faktura_id
    odpowiedzi = iter([_Wynik(None, odrzucona=True), _Wynik("SPOLKA-KSEF-0002")])
    _podstaw_ksef(monkeypatch, lambda *a, **k: next(odpowiedzi))
    oryginalny_dowod = ksiegi_dokumenty._dowod_faktury

    def dowod_bez_wiersza_dla_pierwszej(conn_, *, encja_typ, encja_id):
        if encja_id == pierwsza:
            raise FakturyError("Test: brak wiersza dokumentu.", kod="faktury.faktura_bez_dowodu")
        return oryginalny_dowod(conn_, encja_typ=encja_typ, encja_id=encja_id)

    monkeypatch.setattr(ksiegi_dokumenty, "_dowod_faktury", dowod_bez_wiersza_dla_pierwszej)

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [(p.dosylka.faktura_id, p.dosylka.status) for p in pozycje] == [(pierwsza, "odrzucona"), (druga, "przyjeta")]
    assert "Test: brak wiersza dokumentu." in pozycje[0].dosylka.storno_nieudane
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'przyjeta'", druga) == 1
