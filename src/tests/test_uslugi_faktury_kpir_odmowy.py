"""Odmowy KPiR przy fakturach sprzedaży: przed numerem, po wysyłce, korekta zaliczki, faktura do paragonu, wykonanie zaliczki.

Kwoty liczone ręcznie: faktura 1234,56 zł netto (zwolnienie), zaliczka 12 300,00 zł brutto
przy 23 %: K_P = 12 300 × 23 / 123 = 2 300,00, netto 10 000,00.

KSeF jest zawsze atrapą: `httpx.MockTransport` z rejestratorem zapytań.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from eliczydlo.bledy import FakturyError, KpirError, KsefError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.faktury.wystaw import WynikWystawienia
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy
from tests.test_rejestr_vat_model import _zloz_jpk_recznie
from tests.test_integracja_faktury_kpir import (
    _KSEF_NUMBER,
    _mock_handler,
    _wystaw_rozliczenie_przez_usluge,
    _wystaw_z_awaria_po_wysylce,
    _wystaw_zaliczke_przez_usluge,
    _zbuduj_dane,
    _zbuduj_rozliczenie,
    _zbuduj_zaliczke,
    cfg,
    conn,
)


def _rejestrator(zapytania: list[str]):
    """Atrapa KSeF, która zapisuje każde zapytanie i odpowiada jak `_mock_handler`."""

    def obsluga(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        return _mock_handler(request)

    return obsluga


def _na_daty(sprzedaz: date, wystawienie: date):
    def zbuduj(numer: str) -> DaneFaktury:
        return replace(_zbuduj_dane(numer), data_sprzedazy=sprzedaz, data_wystawienia=wystawienie)

    return zbuduj


def _konfiguracja(tmp_path, *, data_zakonczenia: date | None = None) -> Konfiguracja:
    """Ta sama konfiguracja co fixture `cfg`, z opcjonalnym końcem działalności."""
    dzialalnosc: dict = {"data_rozpoczecia": date(2026, 7, 14)}
    if data_zakonczenia is not None:
        dzialalnosc["data_zakonczenia"] = data_zakonczenia
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _liczba(conn: sqlite3.Connection, zapytanie: str) -> int:
    return int(conn.execute(zapytanie).fetchone()[0])


# --- Odmowa przed rezerwacją numeru i wysyłką do KSeF -----------------------


@pytest.mark.parametrize("przypadek", ["brak_remanentu", "zamkniety_miesiac", "po_zakonczeniu"])
def test_odmowa_kpir_przed_numerem_nie_wysyla_do_ksef_i_nie_zuzywa_numeru(conn, cfg, tmp_path, kontekst, przypadek):
    konfiguracja = cfg
    rok = 2026
    zbuduj = _na_daty(date(2026, 8, 25), date(2026, 8, 25))
    oczekiwany_kod = ""
    if przypadek == "brak_remanentu":
        # Remanent początkowy wpisany tylko dla 2026, sprzedaż w 2027.
        zbuduj = _na_daty(date(2027, 1, 2), date(2027, 1, 2))
        rok = 2027
        oczekiwany_kod = "kpir.remanent_wymagany"
    elif przypadek == "zamkniety_miesiac":
        kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")
        oczekiwany_kod = "kpir.miesiac_zamkniety"
    else:
        konfiguracja = _konfiguracja(tmp_path, data_zakonczenia=date(2026, 8, 1))
        oczekiwany_kod = "kpir.po_zakonczeniu"

    zapytania: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(_rejestrator(zapytania))) as client:
        with pytest.raises(KpirError) as blad:
            uslugi_faktury.wystaw_i_zaksieguj(
                konfiguracja,
                conn,
                zbuduj,
                rok=rok,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=client,
                kontekst=kontekst,
            )

    assert blad.value.kod == oczekiwany_kod
    assert zapytania == [], "odmowa przed numerem: atrapa KSeF nie dostaje żadnego wywołania"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy") == 0, "numer nie został zarezerwowany"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0


def test_zaliczka_w_zamknietym_miesiacu_nie_jest_odmowa(conn, cfg, kontekst):
    """ZAL nie idzie do KPiR (art. 14 ust. 3 pkt 1 PIT), więc zamknięty miesiąc jej nie blokuje."""
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)

    assert zal.dane.numer == "ZAL/2026/1"
    assert zal.kpir_wpis_id is None
    assert zal.odmowa_kpir is None


# --- Korekta zaliczki nie jest przychodem w KPiR ---------------------------


@pytest.mark.parametrize("typ_korekty", [1, 2])
def test_korekta_zaliczki_nie_trafia_na_liste_niezaksiegowanych(conn, cfg, kontekst, typ_korekty):
    """ZAL 123,00 zł brutto, KOR_ZAL na 369,00 zł: korekta zaliczki nie jest przychodem, więc lista
    braków jest pusta (miesiąc da się zamknąć), a `dokoncz-ksiegowanie` nie ma czego domykać. Dla typu 1
    stary warunek odmawiał na ZAL bez wpisów KPiR i blokował zamknięcie."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=zal.dane.numer,
            nowa_kwota_zaplaty=Decimal("369.00"),
            przyczyna="Zwiekszenie zaliczki",
            typ_korekty=typ_korekty,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert kor.kpir_wpis_id is None
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []
    with pytest.raises(FakturyError, match="niedokończonego"):
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, kor.wystawienie.faktura_id, kontekst=kontekst)
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0


# --- Faktura do paragonu nie idzie do KPiR -------------------------------


def test_faktura_do_paragonu_nie_idzie_do_kpir_ani_na_liste(conn, cfg, kontekst):
    """FP 1234,56 zł netto: przychód jest już w raporcie kasy (§ 12 ust. 3 rozporządzenia o KPiR),
    więc zero wpisów KPiR, wiersz rejestru VAT jest, a lista braków pusta."""
    zbuduj = lambda numer: replace(_zbuduj_dane(numer), faktura_do_paragonu=True)  # noqa: E731
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert wynik.kpir_wpis_id is None
    assert wynik.odmowa_kpir is None
    assert wynik.rejestr_vat_id is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0
    assert _liczba(conn, f"SELECT faktura_do_paragonu FROM faktura_sprzedazy WHERE id = {wynik.wystawienie.faktura_id}") == 1
    conn.row_factory = sqlite3.Row
    typ = conn.execute("SELECT typ_dokumentu FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)).fetchone()
    assert typ["typ_dokumentu"] == "FP"
    conn.row_factory = None
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []


def test_korekta_faktury_do_paragonu_tez_bez_kpir(conn, cfg, kontekst):
    zbuduj = lambda numer: replace(_zbuduj_dane(numer), faktura_do_paragonu=True)  # noqa: E731
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        fp = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=fp.dane.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="Zmniejszenie sprzedaży",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert kor.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0
    # Korekta dziedziczy FP z korygowanej (art. 109 ust. 3d ustawy o VAT): ani pierwotna, ani korekta
    # nie zwiększają sprzedaży, więc FK idzie do rejestru jako FP, a nie jako zwykła korekta.
    assert faktury_odtworz.odtworz_z_bazy(conn, fp.wystawienie.faktura_id).faktura_do_paragonu is True
    assert _liczba(conn, f"SELECT faktura_do_paragonu FROM faktura_sprzedazy WHERE id = {kor.wystawienie.faktura_id}") == 1
    conn.row_factory = sqlite3.Row
    typ = conn.execute(
        "SELECT typ_dokumentu FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (kor.wystawienie.faktura_id,),
    ).fetchone()
    conn.row_factory = None
    assert typ["typ_dokumentu"] == "FP"
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []


def test_fp_ze_stawka_0_zapisana_przed_regula_odtwarza_sie_i_daje_sie_skorygowac(conn, cfg, kontekst):
    """FP w stawce 0 powstała, zanim przygotowanie formularza zaczęło odmawiać. Reguła stawek FP nie siedzi
    w `DaneFaktury`, więc taka faktura odtwarza się z bazy, korekta ją przyjmuje i dziedziczy flagę FP."""
    def zbuduj(numer: str) -> DaneFaktury:
        baza = _zbuduj_dane(numer)
        return replace(
            baza,
            faktura_do_paragonu=True,
            tryb_vat="vat",
            pozycje=tuple(replace(p, stawka_vat="0") for p in baza.pozycje),
        )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        fp = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
        odtworzona = faktury_odtworz.odtworz_z_bazy(conn, fp.wystawienie.faktura_id)
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=fp.dane.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="Zmniejszenie sprzedaży",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert (odtworzona.faktura_do_paragonu, odtworzona.pozycje[0].stawka_vat) == (True, "0")
    assert kor.kpir_wpis_id is None
    assert _liczba(conn, f"SELECT faktura_do_paragonu FROM faktura_sprzedazy WHERE id = {kor.wystawienie.faktura_id}") == 1
    assert kor.dane.pozycje[0].stawka_vat == "0"


_NABYWCA_UE_DE = Podmiot(
    nip="123456789", nazwa="Muster GmbH", adres_l1="Hauptstr. 1", adres_l2="10115 Berlin",
    kod_kraju="DE", rodzaj_id="vat_ue",
)


def _zbuduj_dostawe_ue(numer: str, *, stawka: str, potwierdzenie_wywozu: bool) -> DaneFaktury:
    """Dostawa towaru do nabywcy z UE w PLN: 1000,00 zł netto, stawka 0 WDT albo 0 EX z potwierdzeniem wywozu."""
    return replace(
        _zbuduj_dane(numer),
        tryb_vat="vat",
        nabywca=_NABYWCA_UE_DE,
        pozycje=(
            PozycjaFaktury(
                nazwa="Towar", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat=stawka,
            ),
        ),
        potwierdzenie_wywozu=potwierdzenie_wywozu,
    )


@pytest.mark.parametrize("stawka,potwierdzenie", [("0 WDT", False), ("0 EX", True)])
def test_korekta_dostawy_do_nabywcy_z_ue_odtwarza_nabywce_z_xml(conn, cfg, kontekst, stawka, potwierdzenie):
    """Faktura 0 WDT albo 0 EX (z potwierdzeniem wywozu) do nabywcy z UE. Odtworzenie z XML czyta `KodUE`+`NrVatUE`,
    więc korekta TypKorekty=2 przechodzi przez usługę, a jej XML składa się bajt w bajt. Korekta dziedziczy
    potwierdzenie wywozu. Ręcznie: 1000,00 zł netto obniżone do 800,00 zł, różnica −200,00 zł netto i 0,00 zł VAT."""
    zbuduj = lambda numer: _zbuduj_dostawe_ue(numer, stawka=stawka, potwierdzenie_wywozu=potwierdzenie)  # noqa: E731
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wystawiona = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            zbuduj,
            rok=2026,
            nabywca_nip="123456789",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=wystawiona.dane.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="Zmniejszenie dostawy",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )

    assert (kor.dane.netto, kor.dane.vat) == (Decimal("-200.00"), Decimal("0.00"))
    assert kor.dane.nabywca == _NABYWCA_UE_DE
    assert kor.dane.potwierdzenie_wywozu == potwierdzenie
    for faktura_id in (wystawiona.wystawienie.faktura_id, kor.wystawienie.faktura_id):
        odtworzona = faktury_odtworz.odtworz_z_bazy(conn, faktura_id)
        assert odtworzona.nabywca == _NABYWCA_UE_DE
    faktury_odtworz.sprawdz_odtworzenie(
        faktury_odtworz.odtworz_z_bazy(conn, kor.wystawienie.faktura_id),
        Path(kor.wystawienie.sciezka_xml).read_bytes(),
    )


def test_korekta_faktury_w_walucie_obcej_odmawia_przed_numerem(conn, cfg, kontekst):
    """Korekta nie niesie waluty ani kursu NBP faktury korygowanej, więc faktura w walucie obcej odmawia przed
    rezerwacją numeru i wysyłką. Wiersz wstawiony wprost, bo wystawienie w walucie wymaga kursu z NBP."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, status, nr_ksef, data_wystawienia, waluta, "
        "sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, usluga_budowlana, "
        "nabywca_kod_kraju, nabywca_rodzaj_id) VALUES ('FV/2026/1', 2026, 1, 'FV', 'przyjeta', 'KSEF-TEST-1', "
        "'2026-08-25', 'EUR', '1122003017', '123456789', 'Muster GmbH', 'Hauptstr. 1, 10115 Berlin', 'vat', 0, "
        "'DE', 'vat_ue')"
    )
    conn.commit()
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(FakturyError, match="w walucie 'EUR' nie jest jeszcze obsługiwana"):
            uslugi_faktury.koryguj_i_zaksieguj(
                cfg,
                conn,
                kontekst=kontekst,
                numer_korygowanej="FV/2026/1",
                nowe_netto={1: Decimal("800.00")},
                przyczyna="Zmniejszenie sprzedazy",
                typ_korekty=2,
                data_wystawienia=date(2026, 8, 25),
                dzisiaj=date(2026, 8, 25),
                srodowisko="test",
                http=client,
            )
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'FK'") == 0


def test_korekta_bez_remanentu_roku_odmawia_przed_numerem_i_ksef(conn, cfg, kontekst):
    """Korekta TypKorekty=2 z datą 2027-01-02 bez remanentu 2027: odmowa przed rezerwacją numeru FK i przed
    wysyłką, a nie po wysłaniu do KSeF."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        fv = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    zapytania: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(_rejestrator(zapytania))) as client:
        with pytest.raises(KpirError) as blad:
            uslugi_faktury.koryguj_i_zaksieguj(
                cfg,
                conn,
                kontekst=kontekst,
                numer_korygowanej=fv.dane.numer,
                nowe_netto={1: Decimal("800.00")},
                przyczyna="Zmniejszenie sprzedazy",
                typ_korekty=2,
                data_wystawienia=date(2027, 1, 2),
                dzisiaj=date(2027, 1, 2),
                srodowisko="test",
                http=client,
            )

    assert blad.value.kod == "kpir.remanent_wymagany"
    assert zapytania == [], "odmowa przed wysyłką: atrapa KSeF nie dostaje żadnego wywołania"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'FK'") == 0, "numer FK nie zarezerwowany"


# --- Odmowa po wysyłce wraca wynikiem, komenda domknięcia ----------------


def test_odmowa_kpir_po_wysylce_wraca_wynikiem_a_rejestr_vat_zostaje(conn, cfg, monkeypatch, kontekst):
    """Odmowa, której kontrola przed numerem nie złapała (wyścig), nie jest wyjątkiem: faktura już
    jest w KSeF, więc wynik niesie powód, a rejestr VAT i PDF zostają zapisane."""

    def odmow(*_a, **_kw):
        raise KpirError("symulacja odmowy po wysyłce", kod="kpir.remanent_wymagany")

    monkeypatch.setattr(uslugi_faktury, "zaksieguj_przychod_z_faktury", odmow)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert wynik.kpir_wpis_id is None
    assert wynik.odmowa_kpir is not None
    assert "symulacja odmowy po wysyłce" in wynik.odmowa_kpir
    assert wynik.rejestr_vat_id is not None
    braki = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert [b.faktura_id for b in braki] == [wynik.wystawienie.faktura_id]
    assert braki[0].brak_kpir is True and braki[0].brak_rejestru_vat is False


def test_cli_dokonczenie_wola_usluge_zgodnie_z_jej_sygnatura(monkeypatch, capsys):
    """Stub ma sygnaturę `uslugi.faktury.dokoncz_ksiegowanie`, więc argument spoza niej albo brakujący kończy się
    TypeError. Bez `--gtu` i `--tp` CLI oddaje usłudze `None` (obowiązują oznaczenia zapisane przy fakturze) i
    wypisuje domknięcie."""
    import argparse
    import sqlite3
    from types import SimpleNamespace

    from eliczydlo import __main__ as cli
    from eliczydlo.uslugi import ksiegi_dokumenty

    def usluga_kpir(cfg, conn, faktura_id, *, kontekst, gtu=None, tp=None):
        assert (gtu, tp) == (None, None)
        return SimpleNamespace(
            faktura=SimpleNamespace(numer="FV/2026/7"),
            odmowa_kpir=None,
            nie_dokonczono=None,
            kpir_wpis_id=3,
            rejestr_vat_id=4,
            korekta_jpk=None,
            wizualizacja=None,
            eksport=[],
        )

    monkeypatch.setattr(uslugi_faktury, "dokoncz_ksiegowanie", usluga_kpir)
    monkeypatch.setattr(ksiegi_dokumenty, "prowadzi_ksiegi_handlowe", lambda cfg: False)
    monkeypatch.setattr(cli, "_otworz_baze", lambda args: (SimpleNamespace(), sqlite3.connect(":memory:")))
    monkeypatch.setattr(cli, "_kontekst", lambda cfg, opis: None)
    monkeypatch.setattr(cli, "_wypisz_wizualizacje", lambda wizualizacja: None)

    kod = cli._polecenie_faktury_dokoncz_ksiegowanie(
        argparse.Namespace(faktura=7, termin=None, gtu=None, tp=None, forma_zaplaty=None)
    )

    assert kod == 0
    assert "Domknięto księgowanie faktury FV/2026/7." in capsys.readouterr().out


def test_zastrzezenie_po_wysylce_laczy_odmowe_i_niedokonczenie():
    """Okna i strona czytają zastrzeżenie jedną funkcją: odmowa KPiR i niedokończony zapis idą razem,
    a wynik bez obu nie budzi żadnego ostrzeżenia. Spółka nie ma `odmowa_kpir`, więc brak pola nie jest błędem."""
    from types import SimpleNamespace

    assert uslugi_faktury.zastrzezenie_po_wysylce(SimpleNamespace(odmowa_kpir=None, nie_dokonczono=None)) is None
    assert uslugi_faktury.zastrzezenie_po_wysylce(SimpleNamespace(nie_dokonczono=None)) is None
    assert uslugi_faktury.zastrzezenie_po_wysylce(SimpleNamespace(odmowa_kpir="A", nie_dokonczono="B")) == "A\n\nB"
    assert uslugi_faktury.zastrzezenie_po_wysylce(SimpleNamespace(odmowa_kpir=None, nie_dokonczono="B")) == "B"


def _wysylki_faktur(zapytania: list[str]) -> list[str]:
    """Wysyłki faktury do KSeF: `POST .../sessions/online/{ref}/invoices`, bez odczytów statusu."""
    return [z for z in zapytania if z.startswith("POST") and z.endswith("/invoices")]


def test_blad_eksportu_po_zatwierdzeniu_wraca_wynikiem_z_numerem_ksef(conn, cfg, monkeypatch, kontekst):
    """Plik eksportu zablokowany (Excel) pada PO zatwierdzeniu zapisu. Faktura jest w KSeF i w KPiR, więc
    wynik niesie numer KSeF i zakaz ponownej wysyłki zamiast wyjątku, który zachęca do drugiego kliknięcia."""

    def zablokowany(*_a, **_kw):
        raise PermissionError("plik eksportu otwarty w Excelu")

    monkeypatch.setattr(uslugi_faktury, "eksportuj_po_zmianie", zablokowany)
    zapytania: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(_rejestrator(zapytania))) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert len(_wysylki_faktur(zapytania)) == 1, "jedna wysyłka, bez ponowienia"
    assert wynik.nie_dokonczono is not None
    assert _KSEF_NUMBER in wynik.nie_dokonczono
    assert "NIE WYSTAWIAJ" in wynik.nie_dokonczono
    assert "dokoncz-ksiegowanie" in wynik.nie_dokonczono
    assert "PermissionError" in wynik.nie_dokonczono
    assert wynik.kpir_wpis_id is not None, "zapis zatwierdzony przed eksportem zostaje"
    assert wynik.rejestr_vat_id is not None
    assert wynik.eksport == []
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zaksiegowanie.nie_dokonczono'"
    ) == 1


def test_blad_rejestru_vat_po_wysylce_cofa_zapis_a_dokoncz_domyka_sprawe(conn, cfg, monkeypatch, kontekst):
    """Rejestr VAT pada w transakcji po wysyłce: KPiR wycofuje się razem z nim, wynik niesie numer KSeF
    i opis. Komenda dokończenia dopisuje brakujące, a faktura znika z listy niezaksięgowanych."""

    def wybuchnij(*_a, **_kw):
        raise RuntimeError("symulacja awarii rejestru VAT po wysyłce")

    monkeypatch.setattr("eliczydlo.rejestr_vat.model.zasilanie_sprzedaz", wybuchnij)
    zapytania: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(_rejestrator(zapytania))) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )

    assert len(_wysylki_faktur(zapytania)) == 1
    assert wynik.kpir_wpis_id is None and wynik.rejestr_vat_id is None
    assert wynik.nie_dokonczono is not None and "symulacja awarii rejestru VAT" in wynik.nie_dokonczono
    assert _KSEF_NUMBER in wynik.nie_dokonczono
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0

    monkeypatch.undo()
    faktura_id = wynik.wystawienie.faktura_id
    domkniecie = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert domkniecie.kpir_wpis_id is not None
    assert domkniecie.rejestr_vat_id is not None
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []
    assert len(_wysylki_faktur(zapytania)) == 1, "dokończenie nie wysyła faktury drugi raz"


def test_storno_do_zamknietego_sierpnia_zostaje_biuru(conn, cfg, monkeypatch, kontekst):
    """Faktura w KSeF, miesiąc zamknięty. Odmowa mówi, czego brakuje, i nie podaje komendy, bo przychód
    nie może iść do późniejszego miesiąca. Program nie wpisuje przychodu do zamkniętego sierpnia i nie
    przenosi go do września: faktura z 25.08 ma przychód w sierpniu (art. 14 ust. 1c PIT), więc wrzesień
    nie jest poprawnym wynikiem. Faktura zostaje na liście niezaksięgowanych do rozstrzygnięcia przez biuro,
    a rejestr VAT jest zasilony."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.odmowa_kpir is not None
    assert "miesiąc 2026-08 (dzień przychodu " in wynik.odmowa_kpir
    assert "kpir zaksieguj przychod" not in wynik.odmowa_kpir
    assert _KSEF_NUMBER in wynik.odmowa_kpir
    assert wynik.rejestr_vat_id is not None, "rejestr VAT zasila się niezależnie od odmowy KPiR"
    braki = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert len(braki) == 1 and braki[0].brak_kpir is True and braki[0].brak_rejestru_vat is False

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 25),
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura FV/2026/1 z 2026-08-25",
            kwota_netto=Decimal("1234.56"),
            nip_pracodawcow=[],
            nr_ksef=_KSEF_NUMBER,
            zrodlo_id=faktura_id,
        )
    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0
    assert len(uslugi_faktury.niezaksiegowane(cfg, conn)) == 1
    vat = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchall()
    assert [w[0] for w in vat] == ["2026-08"], "dokładnie jeden wiersz VAT, w sierpniu"


def test_dokonczenie_w_zamknietym_miesiacu_zwraca_odmowe_z_komenda(conn, cfg, monkeypatch, kontekst):
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.kpir_wpis_id is None
    assert wynik.odmowa_kpir is not None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_dokonczenie_ksiegowania.odmowa_kpir'",
    ) == 1


def test_dokonczenie_w_zamknietym_miesiacu_nazywa_miesiac_przychodu(conn, cfg, monkeypatch, kontekst):
    """Usługa wykonana 31.08.2026, faktura wystawiona 3.09.2026, sierpień zamknięty. Przychód należy do
    sierpnia (art. 14 ust. 1c PIT), więc komunikat podaje miesiąc 2026-08 i dzień przychodu 2026-08-31, nie
    wrzesień ani dzień wystawienia. Komenda z wrześniem byłaby przesunięciem przychodu, więc nie może się pojawić."""
    zbuduj = lambda numer: replace(  # noqa: E731
        _zbuduj_dane(numer), data_sprzedazy=date(2026, 8, 31), data_wystawienia=date(2026, 9, 3)
    )
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch, zbuduj=zbuduj, rok=2026)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.kpir_wpis_id is None
    assert wynik.odmowa_kpir is not None
    assert "miesiąc 2026-08 (dzień przychodu 2026-08-31)" in wynik.odmowa_kpir
    assert "2026-09" not in wynik.odmowa_kpir
    assert "--miesiac" not in wynik.odmowa_kpir


# --- Zaliczka pokrywająca całe zamówienie --------------------------------


def _zbuduj_zaliczke_calosc(numer: str) -> DaneFaktury:
    """Zamówienie 10 000,00 zł netto (23 %), zaliczka 12 300,00 zł brutto: pokryła całość."""
    return replace(
        _zbuduj_zaliczke(numer),
        data_wystawienia=date(2026, 3, 10),
        data_sprzedazy=date(2026, 3, 10),
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa projektowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("10000.00"),
                stawka_vat="23",
            ),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("12300.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )


def test_wykonanie_zaliczki_calosc_ksieguje_netto_w_dniu_wykonania(conn, cfg, kontekst):
    """ZAL w marcu: brak przychodu. Wykonanie w kwietniu: jeden wpis 10 000,00 zł powiązany z ZAL."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        zal = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke_calosc,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )
    zal_id = zal.wystawienie.faktura_id

    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0
    assert [z.faktura_id for z in uslugi_faktury.zaliczki_nierozliczone(conn)] == [zal_id]

    wynik = uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst
    )

    assert wynik.netto == Decimal("10000.00")
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT zrodlo_id, miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()
    assert len(wpisy) == 1
    assert (wpisy[0]["zrodlo_id"], wpisy[0]["miesiac"], wpisy[0]["kol11_razem_przychod"]) == (
        zal_id,
        "2026-04",
        "10000.00",
    )
    assert uslugi_faktury.zaliczki_nierozliczone(conn) == []


def test_wykonanie_zaliczki_czesciowej_odmawia_a_rozliczenie_wnosi_netto_raz(conn, cfg, kontekst):
    """ZAL 123,00 zł brutto na zamówienie 1000,00 zł netto (1230,00 brutto): zaliczka pokryła tylko
    część. Wykonanie odmawia, a ROZ wnosi pełne netto 1000,00 zł jeden raz, nie 1100,00 zł."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    zal_id = zal.wystawienie.faktura_id

    with pytest.raises(FakturyError, match="nie pokryła całości"):
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst
        )
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 0

    roz = _wystaw_rozliczenie_przez_usluge(conn, cfg, kontekst, zal)

    assert roz.kpir_wpis_id is not None
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()
    assert [w["kol11_razem_przychod"] for w in wpisy] == ["1000.00"]


def test_rozliczenie_po_wykonaniu_zaliczki_odmawia_przed_numerem(conn, cfg, kontekst):
    """Zaliczka 12 300,00 zł pokryła całe zamówienie 10 000,00 zł netto, więc wykonanie ujęło jej netto w KPiR.
    Po odjęciu zaliczki zostaje zero do zapłaty. ROZ odmawia już przy zbudowaniu danych (`podsumuj_rozliczenie`),
    czyli przed numerem i przed wysyłką. Strażnik „ma już przychód w KPiR” stoi za nią, ale wykonanie wymaga
    pełnego pokrycia zamówienia, więc przy pełnej zaliczce nie jest osiągalny tą drogą."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        zal = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke_calosc,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )
    zal_id = zal.wystawienie.faktura_id
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst)
    zaliczki = uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))

    def zbuduj_roz(numer: str) -> DaneFaktury:
        return replace(_zbuduj_zaliczke_calosc(numer), zaliczka=None, rozliczone_zaliczki=zaliczki)

    zapytania: list[str] = []
    with httpx.Client(transport=httpx.MockTransport(_rejestrator(zapytania))) as client:
        with pytest.raises(ValueError, match="nic nie zostaje do zapłaty"):
            uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                zbuduj_roz,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=client,
                kontekst=kontekst,
                seria="ROZ",
                zaliczki_ids=(zal_id,),
            )

    assert zapytania == [], "odmowa przed wysyłką: atrapa KSeF nie dostaje żadnego wywołania"
    assert _liczba(conn, "SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'ROZ'") == 0
    assert _liczba(
        conn,
        f"SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = {zal_id}",
    ) == 1, "przychód z zaliczki wpisany raz, przez wykonanie"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1


def test_wykonanie_zaliczki_drugi_raz_odmawia(conn, cfg, kontekst):
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        zal = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke_calosc,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )
    zal_id = zal.wystawienie.faktura_id
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst)

    with pytest.raises(FakturyError, match="już w KPiR"):
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_id,), data_wykonania=date(2026, 5, 2), kontekst=kontekst
        )
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1


def _zbuduj_zaliczke_w_ratach(numer: str) -> DaneFaktury:
    """Zamówienie 1000,00 zł netto (1230,00 zł brutto, 23 %). Zaliczka 615,00 zł brutto to połowa, a każda z dwóch
    zaliczek niesie w XML pełne zamówienie."""
    return replace(
        _zbuduj_zaliczke_calosc(numer),
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa projektowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("615.00"), stawka="23", data_otrzymania=date(2026, 3, 10)),
    )


def test_wykonanie_dwoch_zaliczek_pokrywajacych_zamowienie_ksieguje_obie(conn, cfg, kontekst):
    """Ręcznie: dwie zaliczki po 615,00 zł brutto na zamówienie 1230,00 zł brutto. Suma równa się całości, więc
    wykonanie księguje netto każdej zaliczki (615,00 / 1,23 = 500,00 zł) w dniu wykonania: razem 1000,00 zł,
    dwa wpisy KPiR, każdy powiązany ze swoją zaliczką. Pojedyncza z tych zaliczek nie pokrywa całości, więc sama by odmawiała."""
    zal_ids: list[int] = []
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        for _ in range(2):
            zal = uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                _zbuduj_zaliczke_w_ratach,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=client,
                kontekst=kontekst,
                seria="ZAL",
            )
            zal_ids.append(zal.wystawienie.faktura_id)

    wynik = uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, tuple(zal_ids), data_wykonania=date(2026, 4, 20), kontekst=kontekst
    )

    assert wynik.netto == Decimal("1000.00")
    assert [w.netto for w in wynik.zaliczki] == [Decimal("500.00"), Decimal("500.00")]
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT zrodlo_id, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' ORDER BY zrodlo_id"
    ).fetchall()
    assert [(w["zrodlo_id"], w["kol11_razem_przychod"]) for w in wpisy] == [
        (zal_ids[0], "500.00"),
        (zal_ids[1], "500.00"),
    ]
    assert uslugi_faktury.zaliczki_nierozliczone(conn) == []


def test_zapis_sladu_po_wysylce_nie_rzuca_gdy_baza_padla(conn, monkeypatch):
    """Po przyjęciu faktury przez KSeF pełny dysk albo zablokowana baza mogą położyć też zapis śladu. Wtedy zdanie
    dla właściciela wraca z numerem KSeF i zakazem ponownego wystawienia, a nie wyjątkiem, i mówi, że śladu nie ma."""

    def padnij(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(uslugi_faktury.dziennik, "zapisz", padnij)

    zdanie = uslugi_faktury.nie_dokonczono_po_wysylce(
        conn,
        faktura_id=7,
        numer="FV/2026/7",
        nr_ksef="1122003017-20261020-AAAA-BB",
        slad="faktura_zaksiegowanie",
        blad=RuntimeError("zapis KPiR"),
    )

    assert "1122003017-20261020-AAAA-BB" in zdanie
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in zdanie
    assert "w dzienniku zdarzeń NIE ma" in zdanie


def test_wysylka_jpk_bez_wyniku_zamyka_okres_wiersza(conn):
    """Wysyłka JPK_V7M za październik bez zapisanego wyniku może już być w urzędzie. Wiersz za wrzesień liczy się
    jako zamknięty, bo ten plik go niesie (metoda kasowa), a wiersz za listopad jeszcze nie."""
    from eliczydlo.rejestr_vat import model as rv_model

    # Próba wysyłki ma klucz obcy do deklaracji za ten okres (migracja 0015), więc deklaracja idzie pierwsza.
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-10', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES ('2026-10', 'prod', 'token_eus')"
    )
    conn.commit()

    assert rv_model.okres_zamkniety_jpk(conn, "2026-09") is True
    assert rv_model.okres_zamkniety_jpk(conn, "2026-11") is False


def _utrata_odpowiedzi_ksef(*_a, **_k):
    raise httpx.ReadTimeout("brak odpowiedzi KSeF")


def test_wykonanie_zaliczki_odmawia_gdy_korekta_zaliczki_ma_otwarta_probe(conn, cfg, kontekst, monkeypatch):
    """ZAL 123,00 zł brutto na zamówienie 1000,00 zł netto, korygowana na 369,00 zł. Wysyłka korekty (KOR_ZAL) nie
    dostaje odpowiedzi, więc szkic zostaje 'robocza' z otwartą próbą: KSeF mógł ją już przyjąć. Wykonanie odmawia
    kodem `ksef.nierozstrzygnieta_wysylka` przed zapisem. Zaliczka jest też za mała, więc bez tej odmowy padłaby
    odmową „nie pokryła całości”; to rozróżnia obie przyczyny. Liczba wpisów KPiR zostaje."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    zal_id = zal.wystawienie.faktura_id
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_utrata_odpowiedzi_ksef))
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(httpx.ReadTimeout):
            uslugi_faktury.koryguj_i_zaksieguj(
                cfg,
                conn,
                kontekst=kontekst,
                numer_korygowanej=zal.dane.numer,
                nowa_kwota_zaplaty=Decimal("369.00"),
                przyczyna="Zwiekszenie zaliczki",
                typ_korekty=2,
                data_wystawienia=date(2026, 8, 25),
                dzisiaj=date(2026, 8, 25),
                srodowisko="test",
                http=client,
            )
    przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")

    with pytest.raises(KsefError) as blad:
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst
        )
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert "FK/2026/1" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == przed


def test_wykonanie_zaliczki_odmawia_gdy_roz_ma_otwarta_probe(conn, cfg, kontekst, monkeypatch):
    """ZAL 123,00 zł brutto na zamówienie 1000,00 zł netto, rozliczana fakturą ROZ. Wysyłka ROZ nie dostaje
    odpowiedzi, więc szkic ROZ zostaje 'robocza' z otwartą próbą, a jego `rozliczenie_zaliczki` wiąże tę zaliczkę.
    ROZ mogła już przyjąć KSeF i wnieść to samo netto, więc wykonanie odmawia kodem `ksef.nierozstrzygnieta_wysylka`."""
    zal = _wystaw_zaliczke_przez_usluge(conn, cfg, kontekst)
    zal_id = zal.wystawienie.faktura_id
    zaliczki = uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_utrata_odpowiedzi_ksef))
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        with pytest.raises(httpx.ReadTimeout):
            uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                _zbuduj_rozliczenie(zaliczki),
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=client,
                kontekst=kontekst,
                seria="ROZ",
                zaliczki_ids=(zal_id,),
            )
    przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")

    with pytest.raises(KsefError) as blad:
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst
        )
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == przed


def _zaliczka_na_zamowienie(conn, cfg, kontekst, *, nazwa: str, kwota: str) -> int:
    """ZAL offline na zamówienie z jedną pozycją: 1000,00 zł netto, VAT 23 %, czyli 1230,00 zł brutto.
    Offline nie zużywa numeru KSeF, więc kilka zaliczek w jednym teście się nie zderza."""

    def zbuduj(numer: str) -> DaneFaktury:
        return replace(
            _zbuduj_zaliczke(numer),
            pozycje=(
                PozycjaFaktury(
                    nazwa=nazwa, ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"
                ),
            ),
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal(kwota), stawka="23", data_otrzymania=date(2026, 8, 25)),
        )

    wynik = uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        zbuduj,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="offline",
        srodowisko="test",
        kontekst=kontekst,
        seria="ZAL",
    )
    return wynik.wystawienie.faktura_id


def test_wykonanie_zaliczki_z_przyszlosci_i_sprzed_wplaty_odmawia_przed_zapisem(conn, cfg, kontekst, monkeypatch):
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto) wpłacona 25.08.2026 pokrywa całe zamówienie. Przy zegarze
    26.08.2026 wykonanie 27.08.2026 jest z przyszłości, a wykonanie 24.08.2026 wypada przed wpłatą. Obie odmowy
    przychodzą przed zapisem, więc zaliczka nie ma wpisu KPiR. Wykonanie 26.08.2026 przechodzi i wpis powstaje.
    Przed poprawką obie daty przechodzą i wpis powstaje od razu."""
    zaliczka_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 8, 26, 10, 0, tzinfo=UTC))

    for dzien in (date(2026, 8, 27), date(2026, 8, 24)):
        with pytest.raises(FakturyError) as blad:
            uslugi_faktury.zaksieguj_wykonanie_zaliczki(
                cfg, conn, (zaliczka_id,), data_wykonania=dzien, kontekst=kontekst
            )
        assert blad.value.kod == "faktury.wykonanie_zaliczki"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", (zaliczka_id,)
    ).fetchone()[0] == 0

    wynik = uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zaliczka_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    assert wynik.zaliczki[0].kpir_wpis_id is not None
    assert wynik.netto == Decimal("1000.00")


def test_cofniecie_wykonania_zaliczki_stornuje_przychod_i_pozwala_wykonac_ponownie(conn, cfg, kontekst, monkeypatch):
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto) wykonana 26.08.2026 i cofnięta z powodem. Wpis KPiR zostaje,
    storno idzie ujemnym wierszem w tym samym miesiącu. Po cofnięciu suma przychodu sierpnia to 0,00, a zaliczka wraca na
    listoą nierozliczonych. Ponowne wykonanie daje saldo 1000,00. Przed poprawką funkcji cofnięcia nie ma."""
    from eliczydlo.kpir import model as kpir_model

    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )

    podglad = uslugi_faktury.podglad_cofniecia_wykonania(conn, zal_id)
    assert (podglad.netto, podglad.miesiac) == (Decimal("1000.00"), "2026-08")

    wynik = uslugi_faktury.cofnij_wykonanie_zaliczki(
        cfg, conn, zal_id, "pomyłka: zła zaliczka", kontekst=kontekst
    )
    assert (wynik.netto, wynik.miesiac) == (Decimal("-1000.00"), "2026-08")
    assert kpir_model.suma_przychodu(conn, "2026-08") == Decimal("0")
    assert kpir_model.saldo_przychodu_faktury(conn, zal_id) == Decimal("0")
    assert [z.faktura_id for z in uslugi_faktury.zaliczki_nierozliczone(conn)] == [zal_id]

    ponowne = uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    assert ponowne.netto == Decimal("1000.00")
    assert kpir_model.saldo_przychodu_faktury(conn, zal_id) == Decimal("1000.00")
    assert uslugi_faktury.zaliczki_nierozliczone(conn) == []


def test_cofniecie_odmawia_przy_pustym_powodzie_i_bez_przychodu_przed_zapisem(conn, cfg, kontekst, monkeypatch):
    """Pusty powód i zaliczka bez przychodu w KPiR to odmowy przed zapisem: żadnego wpisu nie przybywa."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))

    with pytest.raises(FakturyError) as pusty:
        uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "   ", kontekst=kontekst)
    assert pusty.value.kod == "faktury.wykonanie_zaliczki"

    with pytest.raises(FakturyError) as bez_przychodu:
        uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pomyłka", kontekst=kontekst)
    assert bez_przychodu.value.kod == "faktury.wykonanie_zaliczki"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (zal_id,)).fetchone()[0] == 0


def test_lista_z_przychodem_pokazuje_wykonanie_i_znika_po_cofnieciu(conn, cfg, kontekst, monkeypatch):
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto) wykonana 26.08.2026 ma przychód w sierpniu. Lista z przychodem
    pokazuje ją z miesiącem i dniem wpisu, a po cofnięciu saldo wraca do zera i zaliczki na liście nie ma.
    Przed poprawką funkcja `zaliczki_z_przychodem` nie istnieje, więc test pada na AttributeError."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )

    lista = uslugi_faktury.zaliczki_z_przychodem(conn)
    assert [(z.faktura_id, z.netto, z.miesiac, z.data_zdarzenia) for z in lista] == [
        (zal_id, Decimal("1000.00"), "2026-08", date(2026, 8, 26))
    ]

    uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pomyłka", kontekst=kontekst)
    assert uslugi_faktury.zaliczki_z_przychodem(conn) == []


def test_cofniecie_w_zamknietym_miesiacu_odmawia_bez_zapisu(conn, cfg, kontekst, monkeypatch):
    """Wykonanie w sierpniu, potem sierpień zamknięty. Cofnięcie odmawia kodem `faktury.w_zamknietym_miesiacu` przed
    zapisem, a komunikat mówi, że program nie ma drogi dla zamkniętego miesiąca. Liczba wpisów KPiR zostaje.
    Przed poprawką funkcja cofnięcia nie istnieje (AttributeError)."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")
    kpir_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]

    with pytest.raises(FakturyError) as blad:
        uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pomyłka", kontekst=kontekst)
    assert blad.value.kod == "faktury.w_zamknietym_miesiacu"
    assert "nie ma drogi" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed


def test_zdejmij_ujecie_storno_idzie_do_miesiaca_ostatniego_dodatniego_wpisu(conn, cfg, kontekst, monkeypatch):
    """Zaliczka wykonana w sierpniu, cofnięta (storno w sierpniu), wykonana ponownie we wrześniu. Saldo 1000,00 zł
    netto. Zdjęcie ujoęcia storno (-1000,00 zł) idzie do września, czyli miesiąca ostatniego dodatniego wpisu, a nie do
    sierpnia, gdzie leży pierwszy wpis. Przed poprawką storno trafia do sierpnia, więc asercja o miesiącu pada."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pierwsze", kontekst=kontekst)
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 9, 2), kontekst=kontekst
    )
    # Odmowa JPK i zdjęcie wiersza rejestru VAT to nie przedmiot tego testu; wyłączone, żeby sprawdzić tylko KPiR.
    monkeypatch.setattr(uslugi_faktury, "_sprawdz_jpk_wiersza_odrzuconej", lambda *a, **k: None)
    monkeypatch.setattr("eliczydlo.rejestr_vat.model.wycofaj_sprzedaz", lambda *a, **k: None)
    conn.row_factory = sqlite3.Row
    odrzucona = conn.execute(
        "SELECT id, numer, nabywca_kod_kraju, nabywca_nip, nabywca_nazwa, potwierdzono_9a "
        "FROM faktura_sprzedazy WHERE id = ?",
        (zal_id,),
    ).fetchone()

    uslugi_faktury._zdejmij_ujecie(cfg, conn, odrzucona, None)

    storno = conn.execute(
        "SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
        "AND zrodlo_id = ? ORDER BY id DESC LIMIT 1",
        (zal_id,),
    ).fetchone()
    assert (storno["miesiac"], storno["kol11_razem_przychod"]) == ("2026-09", "-1000.00")


def test_uzupelnienie_kolumny3_wpisuje_numer_ksef_do_wszystkich_wpisow_faktury(conn, cfg, kontekst, monkeypatch):
    """Wykonanie w sierpniu, cofnięcie i wykonanie we wrześniu dają trzy wpisy KPiR bez kolumny 3. Dosyłka numeru KSeF
    wypełnia wszystkie trzy, a eksport idzie za latami wpisów. Przed poprawką wypełnia się tylko pierwszy wpis."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pierwsze", kontekst=kontekst)
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 9, 2), kontekst=kontekst
    )
    conn.execute("UPDATE kpir_wpis SET kol3_nr_ksef = NULL WHERE zrodlo_id = ?", (zal_id,))
    conn.commit()
    lata: list[int] = []
    monkeypatch.setattr(uslugi_ksef, "eksportuj_po_zmianie", lambda cfg_, conn_, rok: lata.append(rok) or [])
    nr_ksef = "1122003017-20260902-0F0F0F000000-3B"

    wynik = uslugi_ksef._uzupelnij_kolumne3(cfg, conn, faktura_id=zal_id, nr_ksef=nr_ksef)

    kolumny = [w[0] for w in conn.execute("SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_id = ? ORDER BY id", (zal_id,))]
    assert kolumny == [nr_ksef, nr_ksef, nr_ksef]
    assert wynik.uzupelniono_teraz is True
    assert lata == [2026]


def test_dwa_cykle_wykonania_i_cofniecia_stornuja_kazdy_w_swoim_miesiacu(conn, cfg, kontekst, monkeypatch):
    """Wykonanie w sierpniu i cofnięcie, potem wykonanie we wrześniu i cofnięcie. Każde storno trafia do miesiąca
    swojego wykonania, a dziennik ma dwa zdarzenia cofnięcia. Przed poprawką storno nie istnieje."""
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="1230.00")
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 9, 3, 10, 0, tzinfo=UTC))

    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 8, 26), kontekst=kontekst
    )
    uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "pierwsze", kontekst=kontekst)
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id,), data_wykonania=date(2026, 9, 2), kontekst=kontekst
    )
    uslugi_faktury.cofnij_wykonanie_zaliczki(cfg, conn, zal_id, "drugie", kontekst=kontekst)

    wpisy = conn.execute(
        "SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
        "AND zrodlo_id = ? ORDER BY id",
        (zal_id,),
    ).fetchall()
    assert [tuple(w) for w in wpisy] == [
        ("2026-08", "1000.00"),
        ("2026-08", "-1000.00"),
        ("2026-09", "1000.00"),
        ("2026-09", "-1000.00"),
    ]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_wykonanie_zaliczki_cofniete'"
    ).fetchone()[0] == 2


def test_wykonanie_zestawu_zaliczek_odmawia_gdy_pozycje_zamowien_sa_rozne(conn, cfg, kontekst):
    """Dwie zaliczki po 615,00 zł brutto, każda na inne zamówienie („Strona” i „Audyt”), ale obie po 1000,00 zł netto
    i 1230,00 zł brutto. Brutto zamówień i nabywca się zgadzają, a 615 + 615 = 1230, więc sama suma przechodziła:
    w KPiR powstałby przychód 1000,00 zł za dwa zamówienia, żadne nie opłacone w całości. Odmowa ma paś
    przed zapisem: KPiR nie dostaje wpisu."""
    zal_strona = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="615.00")
    zal_audyt = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Audyt", kwota="615.00")
    przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")

    with pytest.raises(FakturyError) as blad:
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_strona, zal_audyt), data_wykonania=date(2026, 9, 10), kontekst=kontekst
        )
    assert blad.value.kod == "faktury.wykonanie_zaliczki"
    assert "inne pozycje zamówienia" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == przed


# --- Wiersz poleceń `faktury zaliczka`: wynik po wysyłce ----------------------
#
# Polecenie nie niesie `http`, więc KSeF nie da się podstawić tak jak w usłudze. Test podmienia
# ADAPTER na wynik, który niesie zapis po wysyłce; sprawdza to, co CLI robi z takim wynikiem:
# drukuje zdanie dla właściciela i kończy kodem 1. Samo zdanie z `nie_dokonczono_po_wysylce`
# i `_odmowa_kpir_po_wysylce` jest pokryte przez testy usługi wyżej.


@pytest.fixture
def bez_terminu_dosylki(monkeypatch):
    """Wynik wystawienia jest podstawiony, więc faktury nr 7 nie ma w bazie, a wydruk pyta bazę o termin dosyłki."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    monkeypatch.setattr(uslugi_ksef, "termin_dosylki_faktury", lambda _conn, _faktura_id: None)


def _podmiot_jdg_cli(tmp_path: Path) -> Path:
    return inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowa",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna="jdg",
    ).plik_config


_ARGV_ZALICZKA = (
    "faktury", "zaliczka",
    "--rok", "2026",
    "--data", "2026-08-10",
    "--data-otrzymania", "2026-08-10",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Warszawa",
    "--nip", "1234563218",
    "--nazwa", "Nabywca",
    "--adres-l1", "ul. Kupiecka 2",
    "--adres-l2", "00-002 Warszawa",
    "--pozycja", "Usluga:1:szt:1000.00:23",
    "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
    "--kwota-zaplaty", "1230.00",
    "--stawka", "23",
)


def _wynik_zaliczki_po_wysylce(
    *,
    sciezka_pdf: Path | None,
    kpir_wpis_id: int | None,
    rejestr_vat_id: int | None,
    odmowa_kpir: str | None = None,
    nie_dokonczono: str | None = None,
    ostrzezenie_zapisu: str | None = None,
) -> WynikWystawieniaIZaksiegowania:
    wystawienie = WynikWystawienia(
        faktura_id=7,
        numer="ZAL/2026/1",
        status="wyslana",
        tryb_wystawienia="online",
        nr_ksef=_KSEF_NUMBER,
        sciezka_xml=Path("ZAL-2026-1.xml"),
        sciezka_upo=None,
        ostrzezenia_bialej_listy=[],
        rachunek_iban="PL61109010140000071219812874",
        rachunek_bank=None,
    )
    return WynikWystawieniaIZaksiegowania(
        wystawienie=wystawienie,
        dane=None,
        sciezka_pdf=sciezka_pdf,
        kpir_wpis_id=kpir_wpis_id,
        rejestr_vat_id=rejestr_vat_id,
        eksport=[],
        odmowa_kpir=odmowa_kpir,
        nie_dokonczono=nie_dokonczono,
        ostrzezenie_zapisu=ostrzezenie_zapisu,
    )


_ZDANIE_ODMOWY = (
    f"Faktura ZAL/2026/1 (numer KSeF {_KSEF_NUMBER}) (id=7) jest w KSeF, ale wpisu w KPiR nie ma: "
    "zamknięty miesiąc\n"
    "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF.\n"
    "SKUTEK: rejestr VAT jest zasilony, przychód w KPiR nie. Gdy przyczyna zniknie, "
    "domknij księgowanie: `faktury dokoncz-ksiegowanie --faktura 7`."
)


def test_cli_zaliczka_po_odmowie_kpir_drukuje_zakaz_i_konczy_kodem_1(tmp_path, monkeypatch, capsys, bez_terminu_dosylki):
    from eliczydlo.__main__ import main

    wynik = _wynik_zaliczki_po_wysylce(
        sciezka_pdf=Path("ZAL-2026-1.pdf"),
        kpir_wpis_id=None,
        rejestr_vat_id=3,
        odmowa_kpir=_ZDANIE_ODMOWY,
    )
    monkeypatch.setattr(polecenia, "wystaw_zaliczke_lub_rozliczenie", lambda *a, **k: wynik)

    kod = main(["--config", str(_podmiot_jdg_cli(tmp_path)), *_ARGV_ZALICZKA])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert _KSEF_NUMBER in wydruk
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in wydruk
    assert "faktury dokoncz-ksiegowanie --faktura 7" in wydruk
    # Zaliczka nie jest przychodem, więc zdanie „brak wpisu” nie może zastąpić odmowy.
    assert "zaliczka nie jest przychodem" not in wydruk


def test_cli_zaliczka_po_awarii_zapisu_pomija_puste_pola_i_konczy_kodem_1(tmp_path, monkeypatch, capsys, bez_terminu_dosylki):
    from eliczydlo.__main__ import main

    zdanie = (
        f"Faktura ZAL/2026/1 (numer KSeF {_KSEF_NUMBER}) JEST w KSeF, ale program nie dokończył "
        "zapisu po wysyłce: FakturyError: rejestr VAT\n"
        "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF.\n"
        "CO ZROBIĆ: `faktury dokoncz-ksiegowanie --faktura 7` dopisze brakujący wpis KPiR, "
        "rejestr VAT, PDF i eksport; sprawdza, czego brakuje."
    )
    wynik = _wynik_zaliczki_po_wysylce(
        sciezka_pdf=None,
        kpir_wpis_id=None,
        rejestr_vat_id=None,
        nie_dokonczono=zdanie,
    )
    monkeypatch.setattr(polecenia, "wystaw_zaliczke_lub_rozliczenie", lambda *a, **k: wynik)

    kod = main(["--config", str(_podmiot_jdg_cli(tmp_path)), *_ARGV_ZALICZKA])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in wydruk
    assert "faktury dokoncz-ksiegowanie --faktura 7" in wydruk
    # Pola `None` nie są drukowane jako wynik: żadnego „nie powstał”, „id=None” ani „brak wpisu”.
    assert "PDF:" not in wydruk
    assert "rejestr_vat_sprzedaz id=None" not in wydruk
    assert "zasilono rejestr VAT" not in wydruk
    assert "brak wpisu" not in wydruk


def test_cli_zaliczka_bez_zastrzezenia_konczy_kodem_0(tmp_path, monkeypatch, capsys, bez_terminu_dosylki):
    from eliczydlo.__main__ import main

    wynik = _wynik_zaliczki_po_wysylce(
        sciezka_pdf=Path("ZAL-2026-1.pdf"),
        kpir_wpis_id=None,
        rejestr_vat_id=3,
    )
    monkeypatch.setattr(polecenia, "wystaw_zaliczke_lub_rozliczenie", lambda *a, **k: wynik)

    kod = main(["--config", str(_podmiot_jdg_cli(tmp_path)), *_ARGV_ZALICZKA])

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert "NIE WYSTAWIAJ" not in wydruk
    assert "zaliczka nie jest przychodem" in wydruk


_ARGV_ROZLICZENIE = (
    "faktury", "rozliczenie",
    "--rok", "2026",
    "--data", "2026-08-10",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Warszawa",
    "--nip", "1234563218",
    "--nazwa", "Nabywca",
    "--adres-l1", "ul. Kupiecka 2",
    "--adres-l2", "00-002 Warszawa",
    "--pozycja", "Usluga:1:szt:1000.00:23",
    "--tryb-vat", "vat",
    "--zaliczka", "ZAL/2026/1",
    "--jst", "nie", "--gv", "nie",
)


def test_cli_rozliczenie_ryczaltowca_drukuje_ostrzezenie_ewidencji(tmp_path, monkeypatch, capsys, bez_terminu_dosylki):
    """ROZ podatnika na ryczałcie: wynik nie ma wpisu KPiR, ale niesie ostrzeżenie o ewidencji ryczałtu. CLI ma je
    wypisać, bo inaczej przychód faktury zostaje poza ewidencją. Zdania „zaliczka nie jest przychodem” nie drukuje,
    bo to rozliczenie, a nie zaliczka. Kod wyjścia 0: faktura nie ma odmowy ani niedokończonego zapisu."""
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import faktury as uslugi_faktury

    ostrzezenie = (
        "Podatnik na ryczałcie: przychód tej faktury nie idzie do KPiR. Wpisz go w ewidencji przychodów "
        "ryczałtu: `ryczalt przychod dodaj` (dowód: numer faktury; punkt art. 12 podajesz sam)."
    )
    wynik = _wynik_zaliczki_po_wysylce(
        sciezka_pdf=Path("ROZ-2026-1.pdf"),
        kpir_wpis_id=None,
        rejestr_vat_id=3,
        ostrzezenie_zapisu=ostrzezenie,
    )
    monkeypatch.setattr(polecenia, "wystaw_zaliczke_lub_rozliczenie", lambda *a, **k: wynik)
    monkeypatch.setattr(uslugi_faktury, "faktura_po_numerze", lambda conn, numer: 5)

    kod = main(["--config", str(_podmiot_jdg_cli(tmp_path)), *_ARGV_ROZLICZENIE])

    wydruk = capsys.readouterr().out
    assert kod == 0
    assert f"OSTRZEŻENIE (termin zapisu KPiR): {ostrzezenie}" in wydruk
    assert "zaliczka nie jest przychodem" not in wydruk


# --- Błąd PDF-u albo eksportu PO zatwierdzeniu: polecenie z komunikatu domyka sprawy ---------


@pytest.mark.parametrize("awaria", ["pdf", "eksport"])
def test_blad_po_zatwierdzeniu_domyka_dokoncz_ksiegowanie_bez_dubla(conn, cfg, monkeypatch, kontekst, awaria):
    """Zatwierdzony zapis (KPiR i rejestr VAT) z błędem PDF-u albo eksportu. Komunikat podaje
    `faktury dokoncz-ksiegowanie --faktura ID`: to polecenie musi odtworzyć PDF i ponowić eksport,
    a nie dopisać drugiego wpisu KPiR ani rejestru VAT. Po domknięciu kolejne wywołanie nie ma czego domykać."""

    def wybuch(*a, **k):
        raise OSError(f"symulacja: {awaria} nie działa")

    if awaria == "pdf":
        monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", wybuch)
    else:
        monkeypatch.setattr(uslugi_faktury, "eksportuj_po_zmianie", wybuch)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id

    assert wynik.nie_dokonczono is not None
    assert "symulacja" in wynik.nie_dokonczono
    assert f"faktury dokoncz-ksiegowanie --faktura {faktura_id}" in wynik.nie_dokonczono
    assert wynik.kpir_wpis_id is not None and wynik.rejestr_vat_id is not None
    monkeypatch.undo()

    domkniecie = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert domkniecie.kpir_wpis_id is None
    assert domkniecie.rejestr_vat_id is None
    assert domkniecie.wizualizacja.powod_odmowy is None
    assert domkniecie.wizualizacja.zapisano is True
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 1
    with pytest.raises(FakturyError, match="niedokończonego"):
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)


def test_odmowa_pdf_wynikiem_po_dokonczeniu_zostawia_slad_i_domyka_sie_po_poprawce(conn, cfg, monkeypatch, kontekst):
    """Zapis po wysyłce jest pełny, a PDF nie powstał (wyjątek przy wystawieniu). Pierwsze `dokoncz-ksiegowanie`
    trafia na złą sekcję [faktura] w configu: PDF odmawia WYNIKIEM, bez wyjątku. Taka odmowa musi zostawić ślad
    `nie_dokonczono` w dzienniku i w wyniku (kod wyjścia 1), inaczej kolejne dokończenie nie ma czego domknąć.
    Po poprawie configu drugie dokończenie domyka PDF bez drugiego wpisu KPiR i rejestru VAT."""
    from eliczydlo.bledy import KonfiguracjaError

    def wybuch(*a, **k):
        raise OSError("symulacja: PDF nie powstal")

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", wybuch)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    assert wynik.nie_dokonczono is not None
    monkeypatch.undo()

    def zla_sekcja(cfg):
        raise KonfiguracjaError("symulacja: zła sekcja [faktura] w config.toml")

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "marka_z_konfiguracji", zla_sekcja)
    pierwsze = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert pierwsze.wizualizacja.zapisano is False
    assert "zła sekcja [faktura]" in pierwsze.wizualizacja.powod_odmowy
    assert pierwsze.nie_dokonczono is not None and "zła sekcja [faktura]" in pierwsze.nie_dokonczono
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_dokonczenie_ksiegowania.nie_dokonczono' "
        "AND encja_id = " + str(faktura_id),
    ) >= 1
    monkeypatch.undo()

    drugie = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert drugie.wizualizacja.powod_odmowy is None
    assert drugie.wizualizacja.zapisano is True
    assert drugie.nie_dokonczono is None
    assert drugie.kpir_wpis_id is None and drugie.rejestr_vat_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == 1


def test_lista_pokazuje_pdf_do_dokonczenia_i_znika_po_domknieciu(conn, cfg, monkeypatch, kontekst):
    """Zapis po wysyłce pełny, PDF padł wyjątkiem. Okno i strona włączają przycisk „Dokończ księgowanie” tylko przy
    niepustym `braki_ksiegowania`, więc lista musi pokazać brak PDF-u, a po domknięciu go nie pokazywać."""

    def wybuch(*a, **k):
        raise OSError("symulacja: PDF nie powstal")

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", wybuch)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    monkeypatch.undo()

    def brak_na_liscie() -> str:
        return next(
            w.braki_ksiegowania
            for w in uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, 2026)
            if w.id == faktura_id
        )

    assert brak_na_liscie() == uslugi_faktury.BRAK_PDF_LUB_EKSPORT
    uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)
    assert brak_na_liscie() == ""


def _usun_pdf_bez_sladu(conn, faktura_id: int) -> Path:
    """Proces zabity po zatwierdzeniu: PDF z bazy nie ma na dysku, a dziennik nie ma wpisu `.nie_dokonczono`."""
    sciezka = Path(conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0])
    sciezka.unlink()
    return sciezka


def _braki_ksiegowania(cfg, conn, faktura_id: int) -> str:
    return next(
        w.braki_ksiegowania
        for w in uslugi_faktury.wiersze_roku_z_brakami(cfg, conn, 2026)
        if w.id == faktura_id
    )


def test_usuniety_pdf_po_zatwierdzeniu_domyka_sie_bez_drugiego_wpisu(conn, cfg, kontekst):
    """Zapis w KSeF i w księgach pełny, PDF zniknął z dysku bez śladu w dzienniku. Lista pokazuje brak PDF-u, a
    `dokoncz-ksiegowanie` odtwarza PDF bez drugiego wpisu KPiR i rejestru VAT."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    pdf = _usun_pdf_bez_sladu(conn, faktura_id)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")
    rejestr_przed = _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz")
    assert _braki_ksiegowania(cfg, conn, faktura_id) == uslugi_faktury.BRAK_PDF_LUB_EKSPORT

    domkniecie = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert pdf.is_file()
    assert domkniecie.kpir_wpis_id is None and domkniecie.rejestr_vat_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == kpir_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == rejestr_przed


def test_usuniety_pdf_korekty_domyka_sie_bez_drugiego_wpisu(conn, cfg, kontekst):
    """Ten sam przypadek dla faktury korygującej: po domknięciu PDF korekty wraca, a KPiR i rejestr VAT zostają bez zmian."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        pierwotna = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
        kor = uslugi_faktury.koryguj_i_zaksieguj(
            cfg,
            conn,
            kontekst=kontekst,
            numer_korygowanej=pierwotna.dane.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="Zmniejszenie sprzedaży",
            typ_korekty=2,
            data_wystawienia=date(2026, 8, 25),
            dzisiaj=date(2026, 8, 25),
            srodowisko="test",
            http=client,
        )
    faktura_id = kor.wystawienie.faktura_id
    pdf = _usun_pdf_bez_sladu(conn, faktura_id)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")
    rejestr_przed = _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz")

    uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert pdf.is_file()
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == kpir_przed
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_sprzedaz") == rejestr_przed


def test_dokoncz_nie_ksieguje_drugi_raz_gdy_wpis_kpir_juz_powstal(conn, cfg, kontekst, monkeypatch):
    """Lista braków liczy się przed transakcją. Gdy drugi proces zaksięgował fakturę między odczytem a zapisem,
    dokończenie widzi wpis w transakcji i nie dopisuje drugiego przychodu."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    _usun_pdf_bez_sladu(conn, faktura_id)
    znaleziona = uslugi_faktury.faktura_do_domkniecia_po_zatwierdzeniu(cfg, conn, faktura_id)
    assert znaleziona is not None
    stara_lista = replace(znaleziona, brak_kpir=True)
    monkeypatch.setattr(uslugi_faktury, "faktura_do_domkniecia_po_zatwierdzeniu", lambda *_: stara_lista)
    kpir_przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")

    domkniecie = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert domkniecie.kpir_wpis_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == kpir_przed


def test_wznow_planu_domyka_pdf_po_bledzie_zatwierdzenia(conn, cfg, monkeypatch, kontekst):
    """Plan zostaje `wystawiana`, gdy zapis po zatwierdzeniu nie jest pełny (błąd PDF-u). `faktury plan wznow`
    domyka wtedy PDF bez ponownej wysyłki i bez drugiego wpisu KPiR, a plan przechodzi do `wystawiona`."""
    from eliczydlo.faktury import kartoteka as fak_kartoteka
    from eliczydlo.klienci import polecenia

    def wybuch(*a, **k):
        raise OSError("symulacja: PDF nie działa")

    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", wybuch)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    numer = wynik.wystawienie.numer
    monkeypatch.undo()

    plan_id = fak_kartoteka.wstaw_plan(
        conn,
        zrodlo="podobna",
        szablon_id=None,
        numer_zrodlowy=numer,
        termin=None,
        nabywca_nip="1111111111",
        pola={
            "data_wystawienia": "2026-08-10",
            "data_sprzedazy": "2026-08-10",
            "miejsce_wystawienia": "Warszawa",
            "sprzedawca_adres_l1": "ul. Testowa 1",
            "sprzedawca_adres_l2": "00-001 Warszawa",
            "nabywca_nazwa": "Nabywca",
            "nabywca_adres_l1": "ul. Kupiecka 2",
            "nabywca_adres_l2": "00-002 Warszawa",
            "tryb_vat": "vat",
            "usluga_budowlana": False,
            "waluta": "PLN",
            "nabywca_kod_kraju": "PL",
            "nabywca_rodzaj_id": "nip",
            "jst": False,
            "gv": False,
        },
        pozycje=[
            {
                "nazwa": "Usługa",
                "ilosc": "1",
                "jm": "szt",
                "cena_netto": "1000.00",
                "stawka_vat": "23",
                "zalacznik_15": False,
            }
        ],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )
    # Plan zatwierdzony, zapis po wysyłce niepełny: zostaje `wystawiana`, a znacznik czasu jest sprzed karencji.
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, numer = ?, "
        "zaktualizowano_ts = '2026-12-08T07:00:00Z' WHERE id = ?",
        (faktura_id, numer, plan_id),
    )
    conn.commit()

    wynik_wznowienia = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst)

    assert wynik_wznowienia.stan == "wystawiona"
    status, numer_planu = conn.execute("SELECT status, numer FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()
    assert status == "wystawiona" and numer_planu == numer
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1
    sciezka_pdf = conn.execute("SELECT sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    assert Path(sciezka_pdf).is_file()


def test_wznow_planu_faktury_offline_mowi_o_dosylce_a_nie_o_numerze_ksef(conn, cfg, monkeypatch, kontekst):
    """Faktura offline nie ma numeru KSeF, dopóki nie pojdzie dosyłką. Gdy zapis po zatwierdzeniu nie jest pełny,
    komunikat `faktury plan wznow` ma mówić, że faktura czeka na dosyłkę, a nie `w KSeF (numer None)`."""
    from eliczydlo.faktury import kartoteka as fak_kartoteka
    from eliczydlo.klienci import polecenia

    def wybuch(*a, **k):
        raise OSError("symulacja: PDF nie działa")

    # Bez certyfikatu KOD II PDF offline nie jest w ogóle próbowany (`pdf_bez_kodu_ii`), więc niepełny zapis
    # nie powstaje. Certyfikat jest, a `generuj_pdf` pada: to jest niepełny zapis, który test ma wznowić.
    certyfikat = CertyfikatOffline(klucz=ec.generate_private_key(ec.SECP256R1()), numer_seryjny="5EF1A2B3")
    monkeypatch.setattr(uslugi_faktury, "wczytaj_certyfikat_offline_ksef", lambda cfg, srodowisko: certyfikat)
    monkeypatch.setattr(uslugi_faktury.wizualizacja, "generuj_pdf", wybuch)
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        wynik = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            srodowisko="prod",
            http=client,
            kontekst=kontekst,
        )
    faktura_id = wynik.wystawienie.faktura_id
    numer = wynik.wystawienie.numer

    plan_id = fak_kartoteka.wstaw_plan(
        conn,
        zrodlo="podobna",
        szablon_id=None,
        numer_zrodlowy=numer,
        termin=None,
        nabywca_nip="1111111111",
        pola={
            "data_wystawienia": "2026-08-10",
            "data_sprzedazy": "2026-08-10",
            "miejsce_wystawienia": "Warszawa",
            "sprzedawca_adres_l1": "ul. Testowa 1",
            "sprzedawca_adres_l2": "00-001 Warszawa",
            "nabywca_nazwa": "Nabywca",
            "nabywca_adres_l1": "ul. Kupiecka 2",
            "nabywca_adres_l2": "00-002 Warszawa",
            "tryb_vat": "vat",
            "usluga_budowlana": False,
            "waluta": "PLN",
            "nabywca_kod_kraju": "PL",
            "nabywca_rodzaj_id": "nip",
            "jst": False,
            "gv": False,
        },
        pozycje=[
            {
                "nazwa": "Usługa",
                "ilosc": "1",
                "jm": "szt",
                "cena_netto": "1000.00",
                "stawka_vat": "23",
                "zalacznik_15": False,
            }
        ],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, numer = ?, "
        "zaktualizowano_ts = '2026-12-08T07:00:00Z' WHERE id = ?",
        (faktura_id, numer, plan_id),
    )
    conn.commit()

    # PDF nadal nie powstaje (patch zostaje), więc zapis po zatwierdzeniu jest niepełny.
    wynik_wznowienia = polecenia.wznow_plan_faktury(cfg, conn, plan_id, kontekst=kontekst)

    assert wynik_wznowienia.stan == "wystawiana"
    assert "wystawiona offline, ale zapis nie jest pełny" in wynik_wznowienia.opis
    assert "ksef dosylka" in wynik_wznowienia.opis
    assert "numer None" not in wynik_wznowienia.opis
    assert "w KSeF (numer" not in wynik_wznowienia.opis


def test_wykonanie_zaliczki_po_przejsciu_na_ryczalt_odmawia_bez_wpisu_kpir(conn, cfg, kontekst):
    """ZAL z marca pod profilem liniowym, wykonanie 20.04.2026 po przejściu na ryczałt od 1.04.2026. Ręcznie: zaliczka
    12 300,00 zł brutto przy stawce 23 % to 10 000,00 zł netto. Ryczałt nie prowadzi KPiR, więc wpis przychodu nie
    powstaje i nie ma go w żadnej księdze: odmowa przed zapisem, a liczba wpisów KPiR zostaje."""
    from eliczydlo.podatki import profil as podatki_profil

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        zal = uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            _zbuduj_zaliczke_calosc,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=client,
            kontekst=kontekst,
            seria="ZAL",
        )
    zal_id = zal.wystawienie.faktura_id
    # `zaplanuj_zmiane` odmawia ryczałtu w środku roku (art. 9 ust. 1 ustawy o zryczałtowanym podatku). Baza może mieć
    # taki rok z wcześniejszej wersji programu, więc scena zakłada go wprost: domknięty liniowy i nowy wiersz.
    conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = '2026-03-31' WHERE obowiazuje_do IS NULL")
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 4, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        metoda_kasowa=False,
    )
    przed = _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")
    with pytest.raises(FakturyError) as blad:
        uslugi_faktury.zaksieguj_wykonanie_zaliczki(
            cfg, conn, (zal_id,), data_wykonania=date(2026, 4, 20), kontekst=kontekst
        )
    assert blad.value.kod == "faktury.forma_ryczalt"
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == przed


def test_blad_eksportu_przy_dokonczeniu_wraca_wynikiem_a_zapis_zostaje(conn, cfg, monkeypatch, kontekst):
    """Awaria po wysyłce zostawia księgi puste. Dokończenie zapisuje KPiR i rejestr VAT, a potem eksport
    pada (plik zablokowany). Zapis jest już zatwierdzony, więc błąd wraca wynikiem z numerem KSeF i poleceniem,
    a nie wyjątkiem, który zachęca do drugiego wysłania (AGENTS, reguła 8). Kwota policzona ręcznie:
    zwolnienie, netto 1234,56 zł, więc przychód w KPiR 1234,56 zł."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)

    def zablokowany(*_a, **_kw):
        raise PermissionError("plik eksportu otwarty w Excelu")

    monkeypatch.setattr(uslugi_faktury, "eksportuj_po_zmianie", zablokowany)
    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.nie_dokonczono is not None
    assert _KSEF_NUMBER in wynik.nie_dokonczono
    assert "PermissionError" in wynik.nie_dokonczono
    assert "NIE WYSTAWIAJ" in wynik.nie_dokonczono
    assert "dokoncz-ksiegowanie" in wynik.nie_dokonczono
    assert wynik.eksport == []
    assert wynik.kpir_wpis_id is not None and wynik.rejestr_vat_id is not None
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_dokonczenie_ksiegowania.nie_dokonczono'"
    ) == 1
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute("SELECT kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'").fetchall()
    assert [w["kol11_razem_przychod"] for w in wpisy] == ["1234.56"]

    monkeypatch.undo()
    powtorka = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)
    assert powtorka.nie_dokonczono is None, "komenda dokończenia domyka eksport bez drugiego wpisu KPiR"
    assert powtorka.kpir_wpis_id is None and powtorka.rejestr_vat_id is None
    assert _liczba(conn, "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'") == 1


def test_dokonczenie_bierze_date_wystawienia_z_xml_faktury(conn, cfg, monkeypatch, kontekst):
    """Awaria bazy wyzerowała datę wystawienia wysłanej faktury, a XML z KSeF nosi ją w P_1 (2026-08-25). Dokończenie
    czyta datę z dokumentu, zapisuje ją w wierszu i w dzienniku, potem księguje. Kwota policzona ręcznie: zwolnienie,
    netto 1234,56 zł, dzień przychodu 25.08.2026, więc KPiR 1234,56 zł w sierpniu."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET data_wystawienia = NULL WHERE id = ?", (faktura_id,))
    conn.commit()

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.kpir_wpis_id is not None and wynik.rejestr_vat_id is not None
    assert wynik.faktura.data_wystawienia == date(2026, 8, 25)
    assert conn.execute("SELECT data_wystawienia FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0] == "2026-08-25"
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_uzupelnienie_daty_wystawienia'") == 1
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute("SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'").fetchall()
    assert [(w["miesiac"], w["kol11_razem_przychod"]) for w in wpisy] == [("2026-08", "1234.56")]


def test_dokonczenie_po_zlozonym_jpk_zapisuje_wiersz_i_mowi_o_korekcie_ewidencji(conn, cfg, monkeypatch, kontekst):
    """Faktura w KSeF bez wiersza rejestru VAT (awaria po wysyłce), JPK za jej okres złożony. Odmowa po wysyłce
    nie jest dozwolona, więc dokończenie zapisuje wiersz rejestru VAT, a wynik niesie zdanie o korekcie ewidencji.
    Przed poprawką wynik nie ma pola `korekta_jpk`, a JPK za złożony okres nie jest sprawdzany."""
    from eliczydlo.rejestr_vat import model as rv_model

    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    okres = rv_model.okres_sprzedazy(conn, faktura_id)
    _zloz_jpk_recznie(conn, okres)
    monkeypatch.undo()

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.rejestr_vat_id is not None
    assert wynik.korekta_jpk is not None and "korekt" in wynik.korekta_jpk
    assert wynik.nie_dokonczono is None


def test_dokonczenie_przy_otwartym_jpk_nie_zostawia_zdania_o_korekcie(conn, cfg, monkeypatch, kontekst):
    """To samo dokończenie bez złożonego JPK: wiersz powstaje, a pole `korekta_jpk` zostaje puste."""
    faktura_id = _wystaw_z_awaria_po_wysylce(conn, cfg, monkeypatch)
    monkeypatch.undo()

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert wynik.rejestr_vat_id is not None
    assert wynik.korekta_jpk is None


_ARGV_WYSTAW = (
    "faktury", "wystaw",
    "--rok", "2026",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Warszawa",
    "--nip", "1234563218",
    "--nazwa", "Nabywca",
    "--adres-l1", "ul. Kupiecka 2",
    "--adres-l2", "00-002 Warszawa",
    "--pozycja", "Usluga:1:szt:1000.00:23",
    "--tryb-vat", "vat",
    "--jst", "nie", "--gv", "nie",
)


def test_cli_wystaw_po_awarii_zapisu_bez_pdf_nie_drukuje_pustego_pdf(tmp_path, monkeypatch, capsys, bez_terminu_dosylki):
    """`faktury wystaw` na torze KPiR: faktura JEST w KSeF, zapis po wysyłce padł i PDF nie powstał.
    Wydruk podaje zdanie zastrzeżenia (zakaz ponownego wystawienia), a wiersza `PDF: brak` nie ma:
    pole, którego zapis nie wytworzył, nie jest wynikiem. Tak samo jak w `faktury zaliczka`."""
    from eliczydlo.__main__ import main

    wynik = _wynik_zaliczki_po_wysylce(
        sciezka_pdf=None,
        kpir_wpis_id=None,
        rejestr_vat_id=None,
        nie_dokonczono=(
            f"Faktura FV/2026/1 (numer KSeF {_KSEF_NUMBER}) JEST w KSeF, ale program nie dokończył zapisu "
            "po wysyłce: FakturyError: rejestr VAT\n"
            "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF."
        ),
    )
    wynik = replace(wynik, wystawienie=replace(wynik.wystawienie, numer="FV/2026/1"))
    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", lambda *a, **k: wynik)

    kod = main(["--config", str(_podmiot_jdg_cli(tmp_path)), *_ARGV_WYSTAW])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in wydruk
    assert "PDF:" not in wydruk
