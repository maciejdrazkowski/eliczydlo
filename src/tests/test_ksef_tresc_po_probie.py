"""Szkic po próbie wysyłki bez wyniku wznawia się tylko z TĄ SAMĄ treścią.

Próba zamknięta jako „nie doszła” zostawia szkic `robocza` pod tym samym numerem. Gdyby pierwsza wysyłka jednak
doszła, w KSeF byłyby dwie różne faktury o jednym numerze. `ksef.proba.odmow_gdy_inna_tresc` pilnuje tego na każdej
drodze wystawienia: skrót XML, który wychodzi z programu, musi być skrótem XML wysłanym w poprzedniej próbie.

Atrapa KSeF nie jest ruszana poza `wyslij_fakture` i `uwierzytelnij`. Zegar `DataWytworzeniaFa` jest sterowany, żeby
pokazać, że wznowienie w INNYM czasie dalej daje ten sam XML, bo czas bierze się z zapisanego dokumentu.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bledy import FakturyError, KsefError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import fa3 as faktury_fa3
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kontrahenci import bialalista
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

_RZECZYWISTY_DATETIME = datetime
_NR_KSEF = "1122003017-260825-ABCDEF123456-01"


class _MetaZegar(type):
    """`isinstance(x, datetime)` w `buduj_fa3` ma działać także dla prawdziwych dat z dziennika."""

    def __instancecheck__(cls, obj: object) -> bool:
        return isinstance(obj, _RZECZYWISTY_DATETIME)


def _ustaw_zegar(monkeypatch: pytest.MonkeyPatch, godzina: int) -> None:
    """Zegar programu (`datetime.now` w `buduj_fa3`) stoi na podanej godzinie UTC tego samego dnia."""

    class _Zegar(_RZECZYWISTY_DATETIME, metaclass=_MetaZegar):
        @classmethod
        def now(cls, tz=None):
            return _RZECZYWISTY_DATETIME(2026, 8, 25, godzina, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(faktury_fa3, "datetime", _Zegar)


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


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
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
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    # Ścieżka `uslugi` (ponowienie) odmawia bazy bez zapisanego właściciela, tak jak program po pierwszym otwarciu.
    oznacz_podmiot(polaczenie)
    # JDG prowadzi KPiR: przychód faktury z 2026 roku wymaga remanentu początkowego tego roku przed numerem.
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    yield polaczenie
    polaczenie.close()


def _zainstaluj_wysylke(monkeypatch: pytest.MonkeyPatch, zapisane: list[bytes], *, zerwij_pierwsza: bool) -> None:
    """Atrapa `wyslij_fakture`. Przy `zerwij_pierwsza` pierwsze żądanie pada zerwaniem po zapisie zamiaru wysyłki,
    przed wynikiem (próba bez wyniku). Bez tej flagi każde żądanie przyjmuje KSeF."""

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        zapisane.append(xml_bytes)
        if zerwij_pierwsza and len(zapisane) == 1:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="SESJA-1",
            nr_ksef=_NR_KSEF,
            upo_ref=None,
            upo_xml=None,
            status_kod=200,
            status_opis="OK",
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))


@pytest.fixture
def wysylki(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Każde żądanie wysyłki faktury (bajty XML). Domyślnie pierwsze pada zerwaniem, kolejne przyjmuje KSeF."""
    zapisane: list[bytes] = []
    monkeypatch.setattr(
        ksef_auth,
        "uwierzytelnij",
        lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=()),
    )
    _zainstaluj_wysylke(monkeypatch, zapisane, zerwij_pierwsza=True)
    return zapisane


def _dane(numer: str, cena: str) -> DaneFaktury:
    # JST i GV bez odpowiedzi to odmowa przed numerem (reguła 5), więc scena odpowiada „nie” jak pozostałe testy FA(3).
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip="1122003017",
            nazwa="kowalski.example",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal(cena),
                stawka_vat="zw",
            ),
        ),
    )


def _wystaw(cfg: Konfiguracja, conn, cena: str):
    return faktury_wystaw.wystaw(
        cfg,
        conn,
        lambda numer: _dane(numer, cena),
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
    )


def _proba_niedoszla(cfg: Konfiguracja, conn, cena: str = "500.00") -> int:
    """Pierwsza wysyłka pada bez wyniku, a człowiek zamyka próbę jako „nie doszła”. Zwraca id faktury."""
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        _wystaw(cfg, conn, cena)
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_id,
        doszla=False,
        uzasadnienie="sprawdzono w aplikacji KSeF: faktury nie ma",
        potwierdzono=True,
    )
    return conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0]


def _stan(conn, faktura_id: int) -> tuple:
    """Wszystko, co odmowa nie może ruszyć: wiersz faktury, wiersze dokumentu, bajty pliku, liczba prób."""
    faktura = conn.execute(
        "SELECT numer, status, netto, brutto, sciezka_xml FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    dokumenty = conn.execute(
        "SELECT hash_sha256 FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?",
        (faktura_id,),
    ).fetchall()
    xml = Path(faktura[4]).read_bytes()
    proby = conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0]
    return tuple(faktura), dokumenty, xml, proby


def test_ta_sama_tresc_po_probie_niedoszlej_przechodzi_takze_w_innym_czasie(
    cfg, conn, wysylki, monkeypatch
):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)

    # Ten sam dokument, ale zbudowany o innej godzinie: bez zapisanego czasu skrót by się rozjechał.
    _ustaw_zegar(monkeypatch, godzina=14)
    wynik = _wystaw(cfg, conn, "500.00")

    assert wynik.faktura_id == faktura_id
    assert wynik.numer == "FV/2026/1"
    assert len(wysylki) == 2
    assert wysylki[1] == wysylki[0], "druga wysyłka musi mieć bajt w bajt tę samą treść, czas też"
    assert wynik.nr_ksef == _NR_KSEF


def test_zmieniona_kwota_odmawia_bez_zadnego_zadania_i_bez_zmian_w_bazie(
    cfg, conn, wysylki, monkeypatch
):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn, cena="500.00")
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as odmowa:
        _wystaw(cfg, conn, "600.00")

    assert odmowa.value.kod == ksef_proba.KOD_INNA_TRESC
    assert len(wysylki) == 1, "atrapa KSeF nie może dostać żadnego żądania po odmowie"
    assert _stan(conn, faktura_id) == przed, "wiersz faktury, dokument i plik XML mają zostać jak były"
    assert "ponow-wysylke" in str(odmowa.value)
    assert "--zastepuje FV/2026/1" in str(odmowa.value)


def test_szkic_bez_zadnej_proby_przyjmuje_zmiane_tresci(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)

    def _brak_sieci(*_a, **_k):
        raise httpx.ConnectError("brak połączenia")

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _brak_sieci)
    with pytest.raises(KsefError) as logowanie:
        _wystaw(cfg, conn, "500.00")
    assert logowanie.value.kod == "ksef.logowanie_bez_lacza"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_ksef").fetchone()[0] == 0

    monkeypatch.setattr(
        ksef_auth,
        "uwierzytelnij",
        lambda *_a, **_k: SimpleNamespace(ostrzezenia_bezpieczenstwa=()),
    )
    # Próby jeszcze nie było, więc nie ma czego zrywać: wysyłka z treścią 600,00 ma się udać.
    _zainstaluj_wysylke(monkeypatch, wysylki, zerwij_pierwsza=False)
    wynik = _wystaw(cfg, conn, "600.00")

    assert wynik.numer == "FV/2026/1"
    assert len(wysylki) == 1
    assert b"600.00" in wysylki[0]


def _usun_wpis_dziennika_zbudowania(conn) -> None:
    """Szkic starszy niż wpis `faktura_zbudowana`: program ma tylko wiersz `dokument` i plik XML."""
    conn.execute("DELETE FROM dziennik_zdarzen WHERE operacja = 'faktura_zbudowana'")
    conn.commit()


def _sciezka_xml(conn, faktura_id: int) -> Path:
    return Path(conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])


def test_bez_wpisu_dziennika_wznawia_sie_z_ta_sama_trescia_gdy_dokument_i_plik_sie_zgadzaja(
    cfg, conn, wysylki, monkeypatch
):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)
    _usun_wpis_dziennika_zbudowania(conn)

    _ustaw_zegar(monkeypatch, godzina=14)
    wynik = _wystaw(cfg, conn, "500.00")

    assert wynik.faktura_id == faktura_id
    assert len(wysylki) == 2
    assert wysylki[1] == wysylki[0], "skrót z dokumentu i pliku zgadza się, więc ta sama treść może wyjść"


def test_bez_wpisu_dziennika_odmawia_innej_tresci_bez_zadnego_zadania(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)
    _usun_wpis_dziennika_zbudowania(conn)
    przed = _stan(conn, faktura_id)

    with pytest.raises(KsefError) as odmowa:
        _wystaw(cfg, conn, "600.00")

    assert odmowa.value.kod == ksef_proba.KOD_INNA_TRESC
    assert len(wysylki) == 1
    assert _stan(conn, faktura_id) == przed


def test_bez_pliku_odmawia_i_podaje_sciezke_do_przywrocenia(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)
    _usun_wpis_dziennika_zbudowania(conn)
    sciezka = _sciezka_xml(conn, faktura_id)
    sciezka.unlink()

    with pytest.raises(KsefError) as odmowa:
        _wystaw(cfg, conn, "500.00")

    assert odmowa.value.kod == ksef_proba.KOD_BRAK_SKROTU_PROBY
    assert str(sciezka) in str(odmowa.value)
    assert "przywróć plik XML z własnej kopii" in str(odmowa.value)
    assert len(wysylki) == 1
    assert not sciezka.exists(), "odmowa nie może odtwarzać pliku pośrednio"


def test_plik_z_innym_skrotem_niz_dokument_odmawia_i_podaje_sciezke(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn)
    _usun_wpis_dziennika_zbudowania(conn)
    sciezka = _sciezka_xml(conn, faktura_id)
    sciezka.write_bytes(b"<?xml version='1.0'?><obca/>")

    with pytest.raises(KsefError) as odmowa:
        _wystaw(cfg, conn, "500.00")

    assert odmowa.value.kod == ksef_proba.KOD_BRAK_SKROTU_PROBY
    assert str(sciezka) in str(odmowa.value)
    assert len(wysylki) == 1


def test_ponow_wysylke_wysyla_zapisany_xml_bez_zmian(cfg, conn, wysylki, monkeypatch):
    """Droga z komunikatu odmowy działa od początku do końca: wysyła ten sam XML, bez formularza."""
    _ustaw_zegar(monkeypatch, godzina=10)
    faktura_id = _proba_niedoszla(cfg, conn, cena="500.00")

    wynik = uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert wynik.numer == "FV/2026/1"
    assert wynik.nr_ksef == _NR_KSEF
    assert wynik.status == "przyjeta"
    assert len(wysylki) == 2
    assert wysylki[1] == wysylki[0]
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert (status, nr_ksef) == ("przyjeta", _NR_KSEF)


def test_ponow_wysylke_odmawia_szkicu_bez_proby(cfg, conn, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)

    def _brak_sieci(*_a, **_k):
        raise httpx.ConnectError("brak połączenia")

    # Logowanie pada po zbudowaniu szkicu, zanim powstała próba: szkic istnieje, wysyłki nie było.
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _brak_sieci)
    with pytest.raises(KsefError):
        _wystaw(cfg, conn, "500.00")
    faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0]

    with pytest.raises(FakturyError) as odmowa:
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, faktura_id, kontekst=kontekst_testowy())

    assert odmowa.value.kod == "faktury.ponow_bez_proby"
    assert wysylki == []
