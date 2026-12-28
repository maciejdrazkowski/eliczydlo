"""`kontrahenci sprawdz-gus` i `kontrahenci sprawdz-vies` z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel — nie przez funkcje domenowe. Sieci nie ma: `httpx.Client`
jest na czas testu podmieniony na wersję z `httpx.MockTransport` (ten
sam wzorzec co w `test_cli_kontrahenci_rachunek.py`). Sprawdzany jest
skutek w bazie (wiersz cache, wpis dziennika zdarzeń), nie tylko wypis —
status na ekranie to deklaracja, dowód jest w wierszu bazy."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from xml.sax.saxutils import escape

import httpx
import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_NIP_KONTRAHENTA = "1112223333"
_KOD_VAT = "DE123456789"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sekrety]\nzrodlo = "dpapi"\nkatalog = "sekrety"\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


_KOPERTA_ODP = (
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
    "<s:Body>{cialo}</s:Body></s:Envelope>"
)


def _atrapa_gus(nip: str) -> httpx.MockTransport:
    """Atrapa BIR1 z pełnymi kopertami SOAP, jak w prawdziwej usłudze."""

    def handler(request: httpx.Request) -> httpx.Response:
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return httpx.Response(200, text=_KOPERTA_ODP.format(cialo="<ZalogujResult>sid-atrapa</ZalogujResult>"))
        if "DaneSzukajPodmioty" in tresc:
            raport = (
                "<wynik><dane><Regon>000000001</Regon>"
                f"<Nip>{nip}</Nip><Nazwa>Gmina Testowa</Nazwa>"
                "<Miejscowosc>Testowo</Miejscowosc><KodPocztowy>00-002</KodPocztowy>"
                "<Ulica>ul. Urzędowa</Ulica><NrNieruchomosci>5</NrNieruchomosci>"
                "<NrLokalu /></dane></wynik>"
            )
            return httpx.Response(
                200,
                text=_KOPERTA_ODP.format(
                    cialo=f"<DaneSzukajPodmiotyResult>{escape(raport)}</DaneSzukajPodmiotyResult>"
                ),
            )
        return httpx.Response(200, text=_KOPERTA_ODP.format(cialo="<WylogujResult>true</WylogujResult>"))

    return httpx.MockTransport(handler)


def _atrapa_vies(wazny: bool, identyfikator: str = "VIES-CLI-1") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "valid": wazny,
                "name": "FIRMA UE GMBH" if wazny else "",
                "address": "WEG 1, BERLIN" if wazny else "",
                "requestIdentifier": identyfikator,
                "vatNumber": "123456789",
                "requestDate": "2026-12-06T10:00:00Z",
            },
        )

    return httpx.MockTransport(handler)


def _awaria_sieci() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("brak łączności", request=request)

    return httpx.MockTransport(handler)


def _bez_sieci(monkeypatch, transport: httpx.MockTransport) -> None:
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


def _zasiej_cache(repo: Path) -> None:
    """Baza z podmiotem i wierszem białej listy: status VAT i data sprawdzenia z 2026-01-10."""
    polaczenie = db.polacz(repo / "dane" / "k.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kontrahenci_cache.zapisz(
        polaczenie,
        nip=_NIP_KONTRAHENTA,
        nazwa="Firma A",
        adres="ul. Prosta 1, 00-001 Warszawa",
        status_vat="Czynny",
    )
    polaczenie.execute(
        "UPDATE kontrahenci_cache SET data_zapisu = '2026-01-10' WHERE nip = ?", (_NIP_KONTRAHENTA,)
    )
    polaczenie.commit()
    polaczenie.close()


def _wiersz_cache(repo: Path) -> tuple | None:
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    polaczenie.row_factory = sqlite3.Row
    wiersz = polaczenie.execute(
        "SELECT nazwa, adres, status_vat, data_zapisu FROM kontrahenci_cache WHERE nip = ?",
        (_NIP_KONTRAHENTA,),
    ).fetchone()
    polaczenie.close()
    return None if wiersz is None else tuple(wiersz)


def test_gus_testowe_nie_zmienia_wiersza_cache(repo, capsys, monkeypatch):
    """Dane z środowiska testowego GUS nie nadpisują kontrahenta z białej listy."""
    _zasiej_cache(repo)
    przed = _wiersz_cache(repo)
    _bez_sieci(monkeypatch, _atrapa_gus(_NIP_KONTRAHENTA))

    assert _uruchom(repo, "kontrahenci", "sprawdz-gus", _NIP_KONTRAHENTA) == 0

    wyjscie = capsys.readouterr().out
    assert "Gmina Testowa" in wyjscie
    assert "DANE TESTOWE GUS" in wyjscie
    assert "zapisano do cache kontrahentów (kontrahenci_cache)" not in wyjscie
    assert przed == ("Firma A", "ul. Prosta 1, 00-001 Warszawa", "Czynny", "2026-01-10")
    assert _wiersz_cache(repo) == przed


def test_gus_prod_zapisuje_wiersz_cache(repo, capsys, monkeypatch):
    _zasiej_cache(repo)
    plik_klucza = repo / "sekrety" / NIP_TESTOWY / "klucz-gus.txt"
    plik_klucza.parent.mkdir(parents=True)
    plik_klucza.write_text("klucz-testowy-prod\n", encoding="utf-8")
    _bez_sieci(monkeypatch, _atrapa_gus(_NIP_KONTRAHENTA))

    assert (
        _uruchom(repo, "kontrahenci", "sprawdz-gus", _NIP_KONTRAHENTA, "--srodowisko", "prod") == 0
    )

    wyjscie = capsys.readouterr().out
    assert "ul. Urzędowa 5, 00-002 Testowo" in wyjscie
    assert "zapisano do cache kontrahentów (kontrahenci_cache)" in wyjscie
    nazwa, adres, status_vat, _ = _wiersz_cache(repo)
    assert (nazwa, adres) == ("Gmina Testowa", "ul. Urzędowa 5, 00-002 Testowo")
    assert status_vat == "Czynny", "GUS nie zna statusu VAT i nie ma go prawa zgubić"


def test_gus_awaria_sieci_konczy_sie_ostrzezeniem(repo, capsys, monkeypatch):
    """Nieudane sprawdzenie w GUS to nie sukces polecenia: wydruk ma ostrzeżenie i kod 1, tak jak
    `sprawdz-vies` przy awarii. Przed poprawką funkcja kończyła się kodem 0 po ostrzeżeniu."""
    _bez_sieci(monkeypatch, _awaria_sieci())

    assert _uruchom(repo, "kontrahenci", "sprawdz-gus", _NIP_KONTRAHENTA) == 1

    wyjscie = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wyjscie
    assert "brak łączności" in wyjscie
    assert "zapisano do cache" not in wyjscie


def test_gus_prod_bez_klucza_odmawia(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _atrapa_gus(_NIP_KONTRAHENTA))

    assert (
        _uruchom(repo, "kontrahenci", "sprawdz-gus", _NIP_KONTRAHENTA, "--srodowisko", "prod") == 1
    )

    bledy = capsys.readouterr().err
    assert "klucz" in bledy and "GUS" in bledy


def test_vies_odmowna_konczy_sie_zerem_dowod_w_dzienniku(repo, capsys, monkeypatch):
    """Odmowna odpowiedź VIES jest PEŁNOPRAWNĄ odpowiedzią: kod `0`, bo
    polecenie wykonało swoje zadanie. Dowód zostaje w dzienniku zdarzeń."""
    _bez_sieci(monkeypatch, _atrapa_vies(wazny=False))

    assert _uruchom(repo, "kontrahenci", "sprawdz-vies", _KOD_VAT) == 0

    wyjscie = capsys.readouterr().out
    assert "NIE" in wyjscie
    assert "dzienniku zdarzeń" in wyjscie

    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    polaczenie.row_factory = sqlite3.Row
    wpisy = polaczenie.execute(
        "SELECT operacja, dane_po FROM dziennik_zdarzen WHERE operacja = 'sprawdzenie_vies'"
    ).fetchall()
    polaczenie.close()
    assert len(wpisy) == 1
    assert _KOD_VAT.replace("DE", "", 1) in str(wpisy[0]["dane_po"]) or _KOD_VAT in str(
        wpisy[0]["dane_po"]
    )


def test_vies_zly_kod_odmawia_przed_siecia(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _atrapa_vies(wazny=True))

    assert _uruchom(repo, "kontrahenci", "sprawdz-vies", "POL123") == 1

    bledy = capsys.readouterr().err
    assert "państwem członkowskim" in bledy


def test_vies_awaria_sieci_konczy_sie_jedynka(repo, capsys, monkeypatch):
    """Awaria NIE jest odpowiedzią: kod `1`, żeby skrypt nie mógł uznać
    sprawdzenia za wykonane — jak przy rachunku dostawcy."""
    _bez_sieci(monkeypatch, _awaria_sieci())

    assert _uruchom(repo, "kontrahenci", "sprawdz-vies", _KOD_VAT) == 1

    wyjscie = capsys.readouterr().out
    assert "nie wiadomo" in wyjscie
    assert "OSTRZEŻENIE" in wyjscie


def _atrapa_wykazu_znaleziony(_request: httpx.Request) -> httpx.Response:
    """Biała lista zna podmiot z adresem i statusem VAT; ten sam kształt co w testach usługi."""
    return httpx.Response(
        200,
        json={
            "result": {
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                }
            }
        },
    )


def test_sprawdz_na_dzien_wstecz_nie_mowi_ze_zapisano_gdy_kartoteka_ma_nowszy_wpis(repo, capsys, monkeypatch):
    """Kartoteka ma wpis z 10.01.2026. Sprawdzenie na 15.12.2026 jest nowsze, więc zapis wchodzi. Tu odwrotnie:
    wpis w kartotece ma datę 20.12.2026 (ręczny zapis), a sprawdzenie dotyczy 15.12.2026. Warunek zapisu pomija
    starszą datę, więc wiersz zostaje bez zmian i CLI nie może drukować „zapisano”.
    Przed poprawką CLI drukuje „zapisano … na dzień 2026-12-15” bez sprawdzenia wiersza."""
    _zasiej_cache(repo)
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    polaczenie.execute("UPDATE kontrahenci_cache SET data_zapisu = '2026-12-20' WHERE nip = ?", (_NIP_KONTRAHENTA,))
    polaczenie.commit()
    polaczenie.close()
    _bez_sieci(monkeypatch, httpx.MockTransport(_atrapa_wykazu_znaleziony))

    assert _uruchom(repo, "kontrahenci", "sprawdz", _NIP_KONTRAHENTA, "--data", "2026-12-15") == 0

    wyjscie = capsys.readouterr().out
    assert "zapisano do cache kontrahentów" not in wyjscie
    assert "nowszy wpis z 2026-12-20" in wyjscie
    nazwa, adres, status_vat, data_zapisu = _wiersz_cache(repo)
    assert data_zapisu == "2026-12-20"


def test_sprawdz_na_dzien_z_nowszym_wpisem_zapisuje_i_mowi_zapisano(repo, capsys, monkeypatch):
    """Sprawdzenie na 15.12.2026 przy wpisie z 10.01.2026: zapis wchodzi, data wiersza to 15.12.2026, a CLI drukuje
    „zapisano”. Ta gałąź nie może się zmienić przez poprawkę daty wstecznej."""
    _zasiej_cache(repo)
    _bez_sieci(monkeypatch, httpx.MockTransport(_atrapa_wykazu_znaleziony))

    assert _uruchom(repo, "kontrahenci", "sprawdz", _NIP_KONTRAHENTA, "--data", "2026-12-15") == 0

    wyjscie = capsys.readouterr().out
    assert "zapisano do cache kontrahentów (kontrahenci_cache) na dzień 2026-12-15" in wyjscie
    assert _wiersz_cache(repo)[3] == "2026-12-15"
