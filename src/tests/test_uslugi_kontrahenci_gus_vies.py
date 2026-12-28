"""Testy sklejki `uslugi.kontrahenci.sprawdz_gus_i_zapisz_cache` i
`uslugi.kontrahenci.sprawdz_vies` — te same kontrakty co przy białej
liście: wynik trafia do cache (GUS), dowód sprawdzenia trafia do
dziennika zdarzeń (GUS i VIES), błąd sieci nie przerywa, a odmowa
konfiguracji (brak klucza produkcyjnego) wychodzi PRZED zapytaniem."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from xml.sax.saxutils import escape

import httpx
import pytest

from eliczydlo.bledy import KonfiguracjaError, SekretyError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "sekrety": {"zrodlo": "dpapi", "katalog": "sekrety"},
        },
    )


_KOPERTA_ODP = (
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
    "<s:Body>{cialo}</s:Body></s:Envelope>"
)


def _koperta_odp(cialo: str) -> str:
    return _KOPERTA_ODP.format(cialo=cialo)


def _klucz_prod(tmp_path: Path) -> None:
    """Klucz użytkownika GUS w katalogu sekretów podmiotu: bez niego prod odmawia."""
    plik = tmp_path / "sekrety" / NIP_TESTOWY / "klucz-gus.txt"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_text("klucz-testowy-prod\n", encoding="utf-8")


def _atrapa_gus(nip: str, znaleziony: bool = True, raport_wierszy: str | None = None) -> httpx.Client:
    """Atrapa BIR1 z pełnymi kopertami SOAP, jak w prawdziwej usłudze. `raport_wierszy` to gotowe
    wiersze `<dane>` w `<wynik>`, gdy test potrzebuje kilku wpisów na NIP."""

    def handler(request: httpx.Request) -> httpx.Response:
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return httpx.Response(200, text=_koperta_odp("<ZalogujResult>sid-atrapa</ZalogujResult>"))
        if "DaneSzukajPodmioty" in tresc:
            if not znaleziony:
                return httpx.Response(200, text=_koperta_odp("<DaneSzukajPodmiotyResult></DaneSzukajPodmiotyResult>"))
            raport = raport_wierszy or (
                "<wynik><dane><Regon>000000001</Regon>"
                f"<Nip>{nip}</Nip><Nazwa>Gmina Testowa</Nazwa>"
                "<Miejscowosc>Testowo</Miejscowosc><KodPocztowy>00-002</KodPocztowy>"
                "<Ulica>ul. Urzędowa</Ulica><NrNieruchomosci>5</NrNieruchomosci>"
                "<NrLokalu /></dane></wynik>"
            )
            return httpx.Response(
                200,
                text=_koperta_odp(f"<DaneSzukajPodmiotyResult>{escape(raport)}</DaneSzukajPodmiotyResult>"),
            )
        return httpx.Response(200, text=_koperta_odp("<WylogujResult>true</WylogujResult>"))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_gus_prod_zapisuje_nazwe_i_adres_do_cache(conn, cfg, kontekst, tmp_path):
    _klucz_prod(tmp_path)
    with _atrapa_gus("1112223333") as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is True
    assert wynik.srodowisko == "prod"
    assert wynik.nazwa == "Gmina Testowa"
    assert wynik.adres == "ul. Urzędowa 5, 00-002 Testowo"
    rekord = kontrahenci_cache.pobierz(conn, "1112223333")
    assert rekord is not None
    assert rekord.nazwa == "Gmina Testowa"
    assert rekord.status_vat is None


def test_gus_nie_wymazuje_statusu_vat_z_bialej_listy(conn, cfg, kontekst, tmp_path):
    _klucz_prod(tmp_path)
    kontrahenci_cache.zapisz(
        conn, nip="1112223333", nazwa="Stara nazwa", adres="Stary adres", status_vat="Czynny"
    )

    with _atrapa_gus("1112223333") as client:
        uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    rekord = kontrahenci_cache.pobierz(conn, "1112223333")
    assert rekord is not None
    assert rekord.status_vat == "Czynny", "GUS nie zna statusu VAT i nie ma go prawa zgubić"
    assert rekord.nazwa == "Gmina Testowa"


def test_gus_prod_nie_przesuwa_daty_statusu_vat_na_dzis(conn, cfg, kontekst, tmp_path):
    """Wpis z białej listy: Czynny z 20.08.2026. Sprawdzenie GUS prod robi się dziś i niesie nowy adres. Status VAT
    pochodzi z 20.08.2026, więc `data_zapisu` zostaje 20.08.2026, a adres się zmienia. Dziś data przesuwa się na
    dzień sprawdzenia GUS, czyli asercja `data_zapisu == '2026-08-20'` pada."""
    _klucz_prod(tmp_path)
    kontrahenci_cache.zapisz(
        conn, nip="1112223333", nazwa="Stara nazwa", adres="Stary adres", status_vat="Czynny",
        na_dzien=date(2026, 8, 20),
    )

    with _atrapa_gus("1112223333") as client:
        uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    rekord = kontrahenci_cache.pobierz(conn, "1112223333")
    assert rekord is not None
    assert rekord.data_zapisu == "2026-08-20"
    assert rekord.adres == "ul. Urzędowa 5, 00-002 Testowo"
    assert rekord.status_vat == "Czynny"


def test_zapisz_kontrahenta_nie_przesuwa_daty_statusu_vat(conn, kontekst):
    """Ręczna poprawka adresu kontrahenta z białej listy (Czynny z 20.08.2026) dzień 01.09.2026 nie przesuwa daty
    statusu: `data_zapisu` zostaje 20.08.2026, nazwa i adres są nowe. Dziś data wypada na 01.09.2026."""
    kontrahenci_cache.zapisz(
        conn, nip="1112223333", nazwa="Stara nazwa", adres="Stary adres", status_vat="Czynny",
        na_dzien=date(2026, 8, 20),
    )

    nowy = uslugi_kontrahenci.zapisz_kontrahenta(
        conn, nip="1112223333", nazwa="Nowa nazwa", adres="ul. Nowa 2",
        kontekst=kontekst, dzisiaj=date(2026, 9, 1),
    )

    assert nowy.data_zapisu == "2026-08-20"
    assert nowy.adres == "ul. Nowa 2"
    assert nowy.status_vat == "Czynny"


def test_gus_bez_podmiotu_nie_zapisuje_cache_ale_zostawia_dziennik(conn, cfg, kontekst):
    with _atrapa_gus("9999999999", znaleziony=False) as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "9999999999", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is False
    assert kontrahenci_cache.pobierz(conn, "9999999999") is None
    wpisy = [w for w in dziennik.wpisy(conn, "kontrahenci_cache") if w["operacja"] == "sprawdzenie_gus"]
    assert len(wpisy) == 1


def test_gus_blad_sieci_zostaje_w_dzienniku_nie_rzuca(conn, cfg, kontekst):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is False
    assert wynik.blad is not None
    assert kontrahenci_cache.pobierz(conn, "1112223333") is None
    wpisy = [w for w in dziennik.wpisy(conn, "kontrahenci_cache") if w["operacja"] == "sprawdzenie_gus"]
    assert wpisy and "down" in str(wpisy[0]["dane_po"])


def test_gus_prod_bez_klucza_odmawia_przed_zapytaniem(conn, cfg, kontekst):
    with pytest.raises(SekretyError):
        uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst
        )
    wpisy = dziennik.wpisy(conn, "kontrahenci_cache")
    assert not [w for w in wpisy if w["operacja"] == "sprawdzenie_gus"]


def test_gus_prod_z_kluczem_z_sekretow_dziala(conn, cfg, kontekst, tmp_path: Path):
    plik_klucza = tmp_path / "sekrety" / NIP_TESTOWY / "klucz-gus.txt"
    plik_klucza.parent.mkdir(parents=True)
    plik_klucza.write_text(" klucz-z-sekretow \n", encoding="utf-8")

    with _atrapa_gus("1112223333") as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is True
    plik_klucza.unlink()


def test_gus_testowe_bez_sekcji_sekrety_dziala(conn, tmp_path: Path, kontekst):
    """Domyślne środowisko testowe działa na configach BEZ `[sekrety]`:
    odczyt sekretu bez wskazanego źródła to odmowa `KonfiguracjaError`,
    więc klucz z sekretów może być czytany dopiero przy prod (decyzja
    właściciela: domyślnie test, prod na żądanie)."""
    cfg_bez_sekretow = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"}},
    )

    with _atrapa_gus("1112223333") as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg_bez_sekretow, conn, "1112223333", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is True
    assert wynik.srodowisko == "test"
    assert kontrahenci_cache.pobierz(conn, "1112223333") is None, "test nie zapisuje do cache"


def test_gus_testowe_nie_nadpisuje_istniejacego_kontrahenta(conn, cfg, kontekst):
    """Wynik z rejestru testowego nie zastępuje nazwy i adresu z białej listy,
    które idą na JPK_PKPiR (K_5A, K_5B)."""
    kontrahenci_cache.zapisz(
        conn,
        nip="1112223333",
        nazwa="Firma A",
        adres="ul. Prosta 1, 00-001 Warszawa",
        status_vat="Czynny",
    )

    with _atrapa_gus("1112223333") as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is True, "wynik testowy wraca do wyświetlenia"
    rekord = kontrahenci_cache.pobierz(conn, "1112223333")
    assert rekord is not None
    assert (rekord.nazwa, rekord.adres, rekord.status_vat) == (
        "Firma A",
        "ul. Prosta 1, 00-001 Warszawa",
        "Czynny",
    )


def test_gus_prod_bez_zrodla_sekretow_odmawia_przed_zapytaniem(conn, tmp_path: Path, kontekst):
    """Prod bez `[sekrety] zrodlo` w configu odmawia PRZED zapytaniem
    (`KonfiguracjaError`: program nie wybiera źródła sekretów sam) i nie
    zostawia wpisu w dzienniku, bo sprawdzenie się nie odbyło."""
    cfg_bez_sekretow = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={"firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"}},
    )

    with pytest.raises(KonfiguracjaError):
        uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg_bez_sekretow, conn, "1112223333", srodowisko="prod", kontekst=kontekst
        )
    wpisy = dziennik.wpisy(conn, "kontrahenci_cache")
    assert not [w for w in wpisy if w["operacja"] == "sprawdzenie_gus"]


def test_vies_zapisuje_dowod_w_dzienniku(conn, cfg, kontekst):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": True,
                "name": "FIRMA UE GMBH",
                "address": "WEG 1, BERLIN",
                "requestIdentifier": "VIES-REF-42",
                "vatNumber": "123456789",
                "requestDate": "2026-12-06T10:00:00Z",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = uslugi_kontrahenci.sprawdz_vies(
            cfg, conn, "DE123456789", kontekst=kontekst, client=client
        )

    assert wynik.wazny is True
    wpisy = [w for w in dziennik.wpisy(conn, "kontrahenci") if w["operacja"] == "sprawdzenie_vies"]
    assert len(wpisy) == 1
    assert "VIES-REF-42" in str(wpisy[0]["dane_po"]), "numer referencyjny to dowód sprawdzenia"


def test_vies_odmowna_tez_zostaje_w_dzienniku(conn, cfg, kontekst):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": False,
                "vatNumber": "123456789",
                "requestDate": "2026-12-06T10:00:00Z",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        wynik = uslugi_kontrahenci.sprawdz_vies(
            cfg, conn, "DE 123-456-789", kontekst=kontekst, client=client
        )

    assert wynik.wazny is False
    wpisy = [w for w in dziennik.wpisy(conn, "kontrahenci") if w["operacja"] == "sprawdzenie_vies"]
    assert len(wpisy) == 1


def _wiersz_gus(nazwa: str, *, zakonczona: str = "", silos: str = "6") -> str:
    """Jeden wpis `<dane>` z raportu BIR1 dla NIP 1112223333 (dane fikcyjne)."""
    return (
        "<dane><Regon>000000001</Regon>"
        f"<Nip>1112223333</Nip><Nazwa>{nazwa}</Nazwa>"
        "<Miejscowosc>Testowo</Miejscowosc><KodPocztowy>00-002</KodPocztowy>"
        "<Ulica>ul. Urzędowa</Ulica><NrNieruchomosci>5</NrNieruchomosci>"
        f"<NrLokalu /><SilosID>{silos}</SilosID>"
        f"<DataZakonczeniaDzialalnosci>{zakonczona}</DataZakonczeniaDzialalnosci></dane>"
    )


def test_gus_wybiera_wpis_z_dzialalnoscia_czynna(conn, cfg, kontekst, tmp_path):
    """Dwa wpisy na NIP: pierwszy zakończony (silos 1, 31.05.2019), drugi czynny (silos 6). Program
    bierze czynny i zapisuje jego nazwę do cache. Przed poprawką brał pierwszy wiersz, czyli zakończony."""
    _klucz_prod(tmp_path)
    raport = "<wynik>" + _wiersz_gus("Stara działalność", zakonczona="2019-05-31", silos="1") + _wiersz_gus("Nowa działalność") + "</wynik>"
    with _atrapa_gus("1112223333", raport_wierszy=raport) as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    assert wynik.nazwa == "Nowa działalność"
    assert wynik.zakonczona_dnia is None
    assert kontrahenci_cache.pobierz(conn, "1112223333").nazwa == "Nowa działalność"


def test_gus_dzialalnosc_zakonczona_nie_nadpisuje_cache(conn, cfg, kontekst, tmp_path):
    """Jedyny wpis ma datę zakończenia 31.05.2019: wynik jest znaleziony z tą datą, a cache zostaje
    z dotychczasową nazwą i statusem VAT. Przed poprawką nazwa z zakończonej działalności trafiała do cache."""
    _klucz_prod(tmp_path)
    kontrahenci_cache.zapisz(
        conn, nip="1112223333", nazwa="Stara nazwa", adres="Stary adres", status_vat="Czynny"
    )
    raport = "<wynik>" + _wiersz_gus("Zakończona działalność", zakonczona="2019-05-31") + "</wynik>"
    with _atrapa_gus("1112223333", raport_wierszy=raport) as client:
        wynik = uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
            cfg, conn, "1112223333", srodowisko="prod", kontekst=kontekst, client=client
        )

    assert wynik.znaleziony is True
    assert wynik.zakonczona_dnia == "2019-05-31"
    rekord = kontrahenci_cache.pobierz(conn, "1112223333")
    assert rekord.nazwa == "Stara nazwa"
    assert rekord.status_vat == "Czynny"
