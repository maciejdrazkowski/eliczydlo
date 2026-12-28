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
from cryptography.hazmat.primitives.asymmetric import ec

from eliczydlo.bledy import FakturyError, KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.faktury import wizualizacja
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_ZAPLATA = date(2027, 3, 20)
_DOSTAWA = date(2027, 4, 5)
_TERMIN = date(2027, 4, 20)
_PLATNOSC = date(2027, 4, 10)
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
    # Znaczniki JST i GV: program nie zgaduje, więc scena odpowiada „nie” (jak w test_zaliczki_spolka.py).
    return DaneFaktury(
        jst=False,
        gv=False,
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
        jst=False,
        gv=False,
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
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij))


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
        konta={"srodki_pieniezne": "130"},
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
    # Zaliczka 615,00 brutto zostawia resztę 615,00 do zapłaty. ROZ, który zaliczki kasują całość, program odmawia
    # przed numerem (`podsumuj_rozliczenie`, reszta brutto musi być dodatnia), więc scena ma resztę.
    zal = _wystaw_zal_na(cfg, conn, "615.00")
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

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dekret", zamkniety_okres)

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


def _odpowiedzi(*wyniki):
    """Kolejne odpowiedzi KSeF w kolejności wysyłki: dosyłka bierze faktury po id, czyli ZAL przed ROZ."""
    kolejka = iter(wyniki)
    return lambda *a, **k: next(kolejka)


def _fv(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=_DOSTAWA,
        data_sprzedazy=_DOSTAWA,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
    )


def _wystaw_fv(cfg: Konfiguracja, conn: sqlite3.Connection, *, zastepuje_fakture_id: int | None = None):
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="FV",
        zastepuje_fakture_id=zastepuje_fakture_id,
    )


def _wystaw_zal_na(cfg: Konfiguracja, conn: sqlite3.Connection, kwota: str, *, zastepuje_fakture_id: int | None = None):
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, kwota),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
        zastepuje_fakture_id=zastepuje_fakture_id,
    )


def _wystaw_roz(cfg: Konfiguracja, conn: sqlite3.Connection, zaliczki_ids: tuple[int, ...]):
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, zaliczki_ids)),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="offline",
        offline_przypadek="niedostepnosc",
        seria="ROZ",
        zaliczki_ids=zaliczki_ids,
    )


def _zaplac(conn: sqlite3.Connection, rozrachunek_id: int, kwota: str) -> None:
    """Wpłata odbiorcy z dekretem `wplata_od_odbiorcy`, rozliczona na rozrachunku tej faktury, jak przy wpłacie z wyciągu."""
    wartosc = Decimal(kwota)
    wplata = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(netto=Decimal("0"), vat=Decimal("0"), brutto=wartosc),
        data_operacji=_PLATNOSC,
        data_zaksiegowania=_PLATNOSC,
        opis="Wpłata odbiorcy w teście dosyłki",
        nip=_NIP_ODBIORCY,
        dokument_id=None,
    )
    ksiegi_rozrachunki.rozlicz(
        conn, rozrachunek_id=rozrachunek_id, zapis_id=wplata.zapis_rozrachunkowy_id, kwota=wartosc
    )


def _salda_syntetyczne(conn: sqlite3.Connection) -> dict[str, int]:
    """Saldo Wn minus Ma w groszach po każdym koncie syntetycznym (część przed kropką), bez zer.
    Storno wchodzi z przeciwnym znakiem, więc saldo po stornie wraca do stanu sprzed dekretu."""
    salda: dict[str, int] = {}
    for konto, strona, kwota in conn.execute("SELECT konto_numer, strona, kwota_grosze FROM zapis").fetchall():
        syntetyczne = str(konto).split(".")[0]
        salda[syntetyczne] = salda.get(syntetyczne, 0) + (int(kwota) if strona == "Wn" else -int(kwota))
    return {konto: saldo for konto, saldo in salda.items() if saldo != 0}


def test_jpk_wyslany_za_okres_odmawia_storna_i_zostawia_ujecie(spolka, monkeypatch):
    """A-1 spółka: ZAL 1230,00 offline w okresie z wysłanym JPK_V7M. KSeF odrzuca ZAL przy dosyłce: odrzucenie
    zostaje, storno odmawia z okresem i statusem JPK, wiersz rejestru i dekrety zostają. Ręcznie: wpłata Wn 130
    1230,00, ZAL Wn 201 230,00 i Ma 221 230,00, więc saldo 201 Ma 1000,00. Bez poprawki storno zdejmuje ujęcie,
    więc test jest czerwony."""
    cfg, conn = spolka
    zal_id = _wystaw_zal(cfg, conn).wystawienie.faktura_id
    (okres,) = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (zal_id,)
    ).fetchone()
    # Wysyłka JPK wskazuje deklarację swojego okresu (klucz obcy `jpk_v7m_wysylka.okres`, migracja 0006),
    # więc deklaracja tego okresu powstaje pierwsza.
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'JPK_V7M.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone')",
        (okres,),
    )
    conn.commit()
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    powod = pozycje[0].dosylka.storno_nieudane
    assert powod is not None and "JPK obejmujący" in powod and okres in powod
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'", zal_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", zal_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 0
    assert _salda_syntetyczne(conn) == {"130": 123000, "201": -100000, "221": -23000}
    assert _scalar(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_storno_odrzuconej_nieudane'") == 1
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(conn)] == [
        f"odrzucona-w-ksiegach:{zal_id}"
    ]


def test_storno_fv_oplaconej_w_calosci_odmawia_przed_zapisem(spolka, monkeypatch):
    """A-2 spółka: FV 1230,00 zapłacona w całości, KSeF odrzuca. Storno odmawia (rozrachunek rozliczony wpłatą)
    przed jakimkolwiek zapisem: odrzucenie zostaje, dekrety i rozliczenie wracają z odmową w wyniku. Ręcznie: 700
    Ma 1000,00, VAT 221 Ma 230,00, wpłata Wn 130 1230,00, rozrachunek zamknięty, więc saldo odbiorcy zero."""
    cfg, conn = spolka
    fv = _wystaw_fv(cfg, conn)
    fv_id = fv.wystawienie.faktura_id
    _zaplac(conn, fv.rozrachunek_id, "1230.00")
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    powod = pozycje[0].dosylka.storno_nieudane
    assert powod is not None and "rozliczony" in powod
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'", fv_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rozliczenie_rozrachunku") == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", fv_id) == 1
    assert _salda_syntetyczne(conn) == {"130": 123000, "221": -23000, "700": -100000}


def test_storno_fv_z_wplata_czesciowa_odmawia_zamiast_przypinac_wplaty(spolka, monkeypatch):
    """A-2 spółka: FV 1230,00 z wpłatą 500,00 przed dosyłką. Storno odmawia, bo wpłata jest rozliczeniem
    rozrachunku spoza dekretu. Bez poprawki storno przechodziło, zamykało rozrachunek zapisem storna i zostawiało
    wpłatę przypiętą do zamkniętego rozrachunku, więc test jest czerwony. Ręcznie: wpłata Wn 130 500,00, saldo
    odbiorcy Wn 1230,00 minus Ma 500,00 równa się 730,00."""
    cfg, conn = spolka
    fv = _wystaw_fv(cfg, conn)
    fv_id = fv.wystawienie.faktura_id
    _zaplac(conn, fv.rozrachunek_id, "500.00")
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["odrzucona"]
    powod = pozycje[0].dosylka.storno_nieudane
    assert powod is not None and "rozliczony" in powod
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'", fv_id) == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rozliczenie_rozrachunku") == 1
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", fv_id) == 1
    assert _salda_syntetyczne(conn) == {"130": 50000, ksiegi_rozrachunki.KONTO_ODBIORCY: 73000, "221": -23000, "700": -100000}


def test_fv_oplacona_przed_dosylka_idzie_do_ksef_z_numerem(spolka, monkeypatch):
    """A-5: FV spółki zapłacona w całości przed dosyłką jest wysyłana i dostaje numer KSeF. Zapłata nie wstrzymuje
    wysyłki, bo storno idzie dopiero po odrzuceniu."""
    cfg, conn = spolka
    fv = _wystaw_fv(cfg, conn)
    fv_id = fv.wystawienie.faktura_id
    _zaplac(conn, fv.rozrachunek_id, "1230.00")
    _podstaw_ksef(monkeypatch, _przyjmuj_kolejno())

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    assert [p.dosylka.status for p in pozycje] == ["przyjeta"]
    assert pozycje[0].dosylka.nr_ksef == "SPOLKA-KSEF-0001"
    assert _scalar(
        conn,
        "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'przyjeta' AND nr_ksef = ?",
        fv_id,
        "SPOLKA-KSEF-0001",
    ) == 1


def test_roz_z_reszta_do_zaplaty_zdejmuje_rozliczenie_i_salda_wracaja(spolka, monkeypatch):
    """A-3 spółka: ZAL 615,00 zapłacona, ROZ 1230,00 z rozliczeniem zaliczki 500,00 netto, KSeF odrzuca ROZ.
    Rozliczenie zaliczki zdejmuje się przed głównym, więc storno przechodzi i nic nie zostaje osierocone: zostaje
    jeden wiersz, zapis storna głównego ROZ na jego własnym rozrachunku, a zgodność z księgą zero. Ręcznie przed ROZ:
    130 Wn 615,00, 201 Ma 500,00 (615 wpłata minus 115 VAT), 221 Ma 115,00. Gdyby główny stornował się pierwszy,
    rozliczenie zaliczki zostałoby bez podstawy."""
    cfg, conn = spolka
    zal_id = _wystaw_zal_na(cfg, conn, "615.00").wystawienie.faktura_id
    roz = _wystaw_roz(cfg, conn, (zal_id,))
    roz_id = roz.wystawienie.faktura_id
    assert _scalar(conn, "SELECT COUNT(*) FROM rozliczenie_rozrachunku") == 1
    _podstaw_ksef(monkeypatch, _odpowiedzi(_Wynik("SPOLKA-KSEF-0001"), _Wynik(None, odrzucona=True)))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    statusy = {p.dosylka.faktura_id: p.dosylka for p in pozycje}
    assert statusy[zal_id].status == "przyjeta"
    assert statusy[roz_id].status == "odrzucona"
    assert statusy[roz_id].storno_nieudane is None
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 2
    # Rozliczenie zaliczki (netto 500,00 na ZAL) zdjęte przed stornem głównym. Zostaje jeden wiersz: zapis storna
    # głównego ROZ domyka jego rozrachunek (`stornuj_dekret`), tak jak w KOR_ROZ w test_korekty_spolka.py.
    rozliczenia = conn.execute(
        "SELECT rr.rozrachunek_id, d.storno_do_dekretu_id FROM rozliczenie_rozrachunku AS rr "
        "JOIN zapis AS z ON z.id = rr.zapis_id JOIN dekret AS d ON d.id = z.dekret_id"
    ).fetchall()
    assert [tuple(w) for w in rozliczenia] == [(roz.rozrachunek_id, roz.dekret_id)]
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", roz_id) == 0
    assert _salda_syntetyczne(conn) == {"130": 61500, "201": -50000, "221": -11500}
    zgodnosc = ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_DOSTAWA, konto_syntetyczne="200")
    assert zgodnosc.saldo_ksiegi == zgodnosc.suma_rozrachunkow == Decimal("0")


def test_roz_oplacona_reszta_odmawia_storna_przed_zapisem(spolka, monkeypatch):
    """A-3 spółka, druga połowa: ROZ, której resztę (615,00) zapłacono wpłatą, KSeF odrzuca. Rozrachunek jest
    rozliczony wpłatą spoza ROZ, więc storno odmawia przed zapisem: rozliczenia zaliczki i wpłaty zostają (2),
    wiersz rejestru na miejscu, a salda są takie jak przed stornem. Ręcznie, po ZAL, ROZ i wpłacie reszty:
    130 Wn 615,00 + 615,00 = 1230,00; 201 Ma 615,00 (wpłata zaliczki) - 115,00 (VAT zaliczki) - 500,00
    (rozliczenie zaliczki netto) = 0, więc konta nie ma w saldach; 221 Ma 115,00 (VAT zaliczki) - 115,00 (ten VAT
    przeniesiony na ROZ) + 230,00 (VAT ROZ) = Ma 230,00; 700 Ma 1000,00; 200 Wn 1230,00 (ROZ) - 615,00 (wpłata
    reszty) - 615,00 (zaliczka rozliczona w ROZ) = 0. Razem Wn 3190,00 równa się Ma 3190,00."""
    cfg, conn = spolka
    zal_id = _wystaw_zal_na(cfg, conn, "615.00").wystawienie.faktura_id
    roz = _wystaw_roz(cfg, conn, (zal_id,))
    roz_id = roz.wystawienie.faktura_id
    _zaplac(conn, roz.rozrachunek_id, "615.00")
    _podstaw_ksef(monkeypatch, _odpowiedzi(_Wynik("SPOLKA-KSEF-0001"), _Wynik(None, odrzucona=True)))

    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))

    statusy = {p.dosylka.faktura_id: p.dosylka for p in pozycje}
    assert statusy[roz_id].status == "odrzucona"
    powod = statusy[roz_id].storno_nieudane
    assert powod is not None and "rozliczony" in powod
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rozliczenie_rozrachunku") == 2
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", roz_id) == 1
    assert _salda_syntetyczne(conn) == {"130": 123000, "221": -23000, "700": -100000}


def test_zastepcza_fv_po_stornie_dosylki_nie_odmawia(spolka, monkeypatch):
    """Pkt 5: po udanym stornie odrzuconej FV (bez wpłaty) zastępcza FV przechodzi. Zdjęcie ujęcia na fakturze
    już zdjętej nic nie robi i nie odmawia. Ręcznie: zastępcza niesie 700 Ma 1000,00, 221 Ma 230,00, odbiorca Wn
    1230,00, a odrzucona zostawia po sobie zero."""
    cfg, conn = spolka
    odrzucona_id = _wystaw_fv(cfg, conn).wystawienie.faktura_id
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))
    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))
    assert pozycje[0].dosylka.storno_nieudane is None
    assert _salda_syntetyczne(conn) == {}

    zastepcza_id = _wystaw_fv(cfg, conn, zastepuje_fakture_id=odrzucona_id).wystawienie.faktura_id

    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", odrzucona_id) == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", zastepcza_id) == 1
    assert _salda_syntetyczne(conn) == {"700": -100000, "221": -23000, ksiegi_rozrachunki.KONTO_ODBIORCY: 123000}


def test_zastepcza_zal_po_stornie_dosylki_nie_odmawia(spolka, monkeypatch):
    """Pkt 5 dla ZAL: po udanym stornie odrzuconej zaliczki (wpłata i VAT) zastępcza ZAL przechodzi. Ręcznie:
    zastępcza niesie wpłatę Wn 130 1230,00, 201 Ma 1000,00 (1230 wpłata minus 230 VAT), 221 Ma 230,00."""
    cfg, conn = spolka
    odrzucona_id = _wystaw_zal(cfg, conn).wystawienie.faktura_id
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))
    pozycje = uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))
    assert pozycje[0].dosylka.storno_nieudane is None
    assert _salda_syntetyczne(conn) == {}

    zastepcza_id = _wystaw_zal_na(cfg, conn, "1230.00", zastepuje_fakture_id=odrzucona_id).wystawienie.faktura_id

    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", odrzucona_id) == 0
    assert _scalar(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", zastepcza_id) == 1
    assert _salda_syntetyczne(conn) == {"130": 123000, "201": -100000, "221": -23000}


def _spy_generuj_pdf(monkeypatch) -> list[dict]:
    """Zapisuje argumenty każdego `generuj_pdf` i puszcza prawdziwą funkcję, więc PDF na dysku powstaje naprawdę."""
    wywolania: list[dict] = []
    oryginal = wizualizacja.generuj_pdf

    def _spy(dane, xml_bytes, **kwargs):
        wywolania.append(kwargs)
        return oryginal(dane, xml_bytes, **kwargs)

    monkeypatch.setattr(wizualizacja, "generuj_pdf", _spy)
    return wywolania


def test_pdf_offline_spolki_bez_certyfikatu_nie_powstaje_jak_w_jdg(spolka, monkeypatch):
    """Faktura FV offline spółki bez numeru KSeF i bez certyfikatu KOD II: PDF nie powstaje z powodem `pdf_bez_kodu_ii`,
    tak jak w torze JDG. Ręcznie: FV 1230,00 zł brutto (netto 1000,00, VAT 230,00). Przed poprawką `generuj_pdf`
    nie dostawał `offline` ani `kod_ii`, więc powstawał plik bez KOD II i ten test jest czerwony."""
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda cfg, srodowisko: None)
    wywolania = _spy_generuj_pdf(monkeypatch)

    wynik = _wystaw_fv(cfg, conn)

    assert wynik.wystawienie.nr_ksef is None
    assert wywolania == []
    assert wynik.sciezka_pdf is None
    assert wynik.nie_dokonczono is None
    assert conn.execute(
        "SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (wynik.wystawienie.faktura_id,)
    ).fetchone()[0] is None
    assert list(cfg.katalog_glowny.rglob("*.pdf")) == []


def test_pdf_offline_spolki_z_certyfikatem_idzie_z_kod_ii(spolka, monkeypatch):
    """Ta sama FV offline 1230,00 zł brutto, ale z certyfikatem KOD II: PDF powstaje z `offline=True` i tym
    certyfikatem, czyli z drugim kodem na dokumencie."""
    cfg, conn = spolka
    certyfikat = CertyfikatOffline(klucz=ec.generate_private_key(ec.SECP256R1()), numer_seryjny="5EF1A2B3")
    monkeypatch.setattr(uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda cfg, srodowisko: certyfikat)
    wywolania = _spy_generuj_pdf(monkeypatch)

    wynik = _wystaw_fv(cfg, conn)

    assert len(wywolania) == 1
    assert wywolania[0]["offline"] is True
    assert wywolania[0]["kod_ii"] is certyfikat
    assert wynik.sciezka_pdf is not None and wynik.sciezka_pdf.is_file()


def test_zdejmij_ujecie_po_nieudanym_stornie_wycofuje_dekrety_spolki(spolka, monkeypatch):
    """Y13-25. Storno dekretów spółki pada (tu atrapą wyjątku, jak w teście wyżej), więc ujęcie stoi i karta jest
    w Skrzynce. Po przywróceniu storna `zdejmij_ujecie_odrzuconej` wystornowuje dekrety i karta znika. Odrzucenie
    zostaje przez cały czas. Rozliczony rozrachunek z opisu zlecenia nie jest tu odtwarzany, tylko odmowa storna."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn)
    faktura_id = zal.wystawienie.faktura_id
    _podstaw_ksef(monkeypatch, lambda *a, **k: _Wynik(None, odrzucona=True))
    oryginalny_stornuj = ksiegi_dekretacja.stornuj_dekret

    def zamkniety_okres(*args, **kwargs):
        raise KsiegiError("Test: zamknięty okres, storno pomocniczego nie wchodzi.")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dekret", zamkniety_okres)
    uslugi_ksef.dosylka_i_eksportuj(cfg, conn, kontekst=kontekst_testowy("dosyłka"))
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(conn)] == [
        f"odrzucona-w-ksiegach:{faktura_id}"
    ]

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dekret", oryginalny_stornuj)
    wynik = uslugi_ksef.zdejmij_ujecie_odrzuconej(cfg, conn, kontekst=kontekst_testowy("zdjęcie"), faktura_id=faktura_id)

    assert wynik.blad_eksportu is None
    assert _scalar(conn, "SELECT COUNT(*) FROM dekret WHERE storno_do_dekretu_id IS NOT NULL") > 0
    assert _scalar(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE id = ? AND status = 'odrzucona'", faktura_id) == 1
    assert uslugi_skrzynka._pozycje_odrzuconych_w_ksiegach(conn) == ()
