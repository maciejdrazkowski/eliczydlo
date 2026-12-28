"""Kurs NBP (api.nbp.pl): ostatni dzień roboczy poprzedzający, numer
tabeli, propozycja do zatwierdzenia.

Sieci tu nie ma: `httpx.Client` dostaje `MockTransport` z odpowiedziami w
kształcie zapisanym z prawdziwego api.nbp.pl
(`zrodla-kurs-nbp/tabela-A-*.json`). Realny kontrakt sprawdza osobny test
z markerem `siec_test` na ustalonych, historycznych tabelach (tabele NBP
nie zmieniają się wstecz).

MUTACJA-DOWOD: usunięcie schodzenia wstecz w `kursy/nbp.py` (jedno
zapytanie o dzień poprzedzający, bez `continue` przy 404) czerwieni
`test_kurs_z_ostatniego_dnia_roboczego`; zamiana parsowania na `r.json()`
(wtedy `float`, nie `Decimal`) czerwieni
`test_kurs_jest_decimal_a_wartosc_do_wpisania_ma_przecinek`; usunięcie
`dziennik.zapisz` w `uslugi/kursy.py` czerwieni
`test_pobranie_zostawia_slad_w_dzienniku`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.klienci import polecenia
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.web.podsumowania_zadan import podsumuj
from eliczydlo.worker import rodzaje as rodzaje_workera
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

#: Dzień zdarzenia w piątek: tabela 231/A/NBP/2026 (EUR 4,4673), sobota i
#: niedziela bez publikacji. Wartości z realnego zapisu api.nbp.pl.
_PIATEK = date(2026, 11, 27)
_PONIEDZIALEK = date(2026, 11, 30)
_WTOREK = date(2026, 12, 1)


def _tabela_json(numer: str, data: str, kursy: dict[str, str]) -> str:
    """Odpowiedź `/api/exchangerates/tables/A/{data}/` dokładnie w
    kształcie z api.nbp.pl; `mid` zostaje LICZBĄ w tekście JSON, żeby
    parsowanie modułu (`parse_float=Decimal`) było sprawdzane naprawdę."""
    pozycje = ", ".join(
        f'{{"currency":"test","code":"{kod}","mid":{mid}}}' for kod, mid in kursy.items()
    )
    return (
        f'[{{"table":"A","no":"{numer}","effectiveDate":"{data}",'
        f'"rates":[{pozycje}]}}]'
    )


#: mapa: data zapytania -> (numer tabeli, kursy) albo None (404, brak publikacji)
_TABELE_PRZYKLADU = {
    "2026-11-27": ("231/A/NBP/2026", {"USD": "4.0754", "EUR": "4.4673"}),
    "2026-11-30": ("232/A/NBP/2026", {"USD": "4.1031", "EUR": "4.4732"}),
}


def _transport(tabele: dict[str, tuple[str, dict[str, str]] | None], zapytania: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        zapytania.append(url)
        dzien = url.split("/tables/A/")[1].split("/")[0]
        wpis = tabele.get(dzien)
        if wpis is None:
            return httpx.Response(404, json={"code": 404, "message": "Not Found - Brak danych"})
        numer, kursy = wpis
        return httpx.Response(200, text=_tabela_json(numer, dzien, kursy))

    return httpx.MockTransport(handler)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})


# --- domena: kursy/nbp.pobierz ---------------------------------------------


def test_kurs_z_ostatniego_dnia_roboczego(tmp_path):
    zapytania: list[str] = []
    transport = _transport(_TABELE_PRZYKLADU, zapytania)
    # Poniedziałek: dzień poprzedzający to niedziela (404), potem sobota
    # (404), potem piątek z tabelą 231.
    wynik = nbp.pobierz("EUR", _PONIEDZIALEK, client=httpx.Client(transport=transport))

    assert wynik.blad is None
    assert wynik.kurs == Decimal("4.4673")
    assert wynik.tabela == "231/A/NBP/2026"
    assert wynik.data_publikacji == _PIATEK
    assert wynik.kurs_do_wpisania == "4,4673"
    dni = [u.split("/tables/A/")[1].split("/")[0] for u in zapytania]
    assert dni == ["2026-11-29", "2026-11-28", "2026-11-27"]


def test_kurs_dla_dnia_roboczego_idzie_z_dnia_poprzedzajacego():
    zapytania: list[str] = []
    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, zapytania)))
    assert wynik.kurs == Decimal("4.4732")
    assert wynik.tabela == "232/A/NBP/2026"
    assert wynik.data_publikacji == _PONIEDZIALEK
    assert len(zapytania) == 1


def test_kurs_jest_decimal_a_wartosc_do_wpisania_ma_przecinek():
    wynik = nbp.pobierz("USD", _WTOREK, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, [])))
    assert isinstance(wynik.kurs, Decimal), "mid z api NBP ma wchodzić jako Decimal, nie float"
    assert wynik.kurs_do_wpisania == "4,1031"


def test_kod_waluty_normalizuje_wielkosc_liter():
    wynik = nbp.pobierz("eur", _WTOREK, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, [])))
    assert wynik.waluta == "EUR"
    assert wynik.kurs == Decimal("4.4732")


def test_zly_kod_waluty_odmawia_przed_siecia():
    zapytania: list[str] = []
    with pytest.raises(NieprawidloweDaneError):
        nbp.pobierz("euro1", _WTOREK, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, zapytania)))
    assert zapytania == [], "odmowa złego wejścia nie kosztuje ani jednego zapytania"


def test_data_z_przyszlosci_odmawia_przed_siecia():
    zapytania: list[str] = []
    przyszla = date.today() + timedelta(days=2)
    with pytest.raises(NieprawidloweDaneError):
        nbp.pobierz("EUR", przyszla, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, zapytania)))
    assert zapytania == []


def test_nieznana_waluta_w_istniejacej_tabeli_to_blad_nie_zgadywanie():
    tabele = {"2026-11-30": ("232/A/NBP/2026", {"EUR": "4.4732"})}
    wynik = nbp.pobierz("XXX", _WTOREK, client=httpx.Client(transport=_transport(tabele, [])))
    assert wynik.kurs is None
    assert wynik.blad is not None
    assert "232/A/NBP/2026" in wynik.blad
    assert "Sprawdź kod waluty" in wynik.blad


def test_awaria_sieci_zwraca_blad_nie_wyjatek():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.blad is not None
    assert wynik.kurs is None
    assert "NIE POBRANO" in wynik.komunikat


def test_timeout_polaczenia_z_nbp_zwraca_blad_nie_wyjatek():
    """Brak odpowiedzi na czas to wyjątek transportu httpx (nie kod HTTP), więc omija `raise_for_status`
    i wpada w gałąź `except (httpx.HTTPError, ValueError)`: wynik ma `blad` z treścią wyjątku."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout połączenia z NBP", request=request)

    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.kurs is None
    assert wynik.blad == "timeout połączenia z NBP"
    assert "NIE POBRANO" in wynik.komunikat


def test_html_z_kodem_200_zamiast_json_zwraca_blad_nie_wyjatek():
    """Strona przerwy technicznej z kodem 200 nie jest JSON-em: `json.loads` rzuca `ValueError` i wynik ma `blad`."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>Przerwa techniczna</body></html>")

    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.kurs is None
    assert wynik.blad is not None
    assert "NIE POBRANO" in wynik.komunikat


def test_tabela_bez_pola_mid_to_blad_nie_keyerror():
    """Próbka odpowiedzi bez `mid` (kształt tabeli C: bid/ask — `mid`
    dotyczy tylko tabel A i B, instrukcja api.nbp.pl): moduł wraca z
    `blad` jak za każdą inną nieczytelną odpowiedź, nie `KeyError`."""

    def handler(request: httpx.Request) -> httpx.Response:
        dzien = str(request.url).split("/tables/A/")[1].split("/")[0]
        return httpx.Response(
            200,
            text=(
                f'[{{"table":"A","no":"232/A/NBP/2026","effectiveDate":"{dzien}",'
                '"rates":[{"currency":"euro","code":"EUR","bid":4.4680,"ask":4.4780}]}]'
            ),
        )

    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.kurs is None
    assert wynik.tabela is None
    assert wynik.data_publikacji is None
    assert "nie ma kursu" in wynik.blad


def test_brak_publikacji_w_granicy_limitu_odmawia():
    zapytania: list[str] = []
    wynik = nbp.pobierz("EUR", _WTOREK, client=httpx.Client(transport=_transport({}, zapytania)))
    assert wynik.blad is not None
    assert "art. 31a" in wynik.blad
    # Komunikat nazywa zakres danych API zamiast
    # „poczekaj na publikację" dla daty sprzed 2002-01-02.
    assert "2002-01-02" in wynik.blad
    assert len(zapytania) == nbp.MAX_DNI_WSTECZ


def test_kurs_obowiazujacy_dzis_bez_tabeli_odmawia(monkeypatch):
    """Dzisiejsza tabela NBP jeszcze nie wyszła (dzień roboczy): wycena bilansowa
    nie bierze po cichu kursu z wczoraj, tylko zwraca błąd. Ręcznie: 2026-12-01 to
    wtorek, tabela na ten dzień nie istnieje, więc jedyne zapytanie dotyczy 2026-12-01."""
    monkeypatch.setattr(nbp, "_dzis", lambda: _WTOREK)
    zapytania: list[str] = []
    wynik = nbp.kurs_obowiazujacy("EUR", _WTOREK, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, zapytania)))
    assert wynik.kurs is None
    assert wynik.tabela is None
    assert wynik.blad is not None
    assert "tabela na dziś nie jest jeszcze ogłoszona" in wynik.blad
    assert "12:15" in wynik.blad, "komunikat ma podpowiedzieć, o której tabela wychodzi i co zrobić"
    dni = [u.split("/tables/A/")[1].split("/")[0] for u in zapytania]
    assert dni == ["2026-12-01"], "odmowa bez schodzenia wstecz do 2026-11-30"


def test_kurs_obowiazujacy_sobota_bez_tabeli_schodzi_do_piatku(monkeypatch):
    """Sobota 2026-11-28 bez tabeli nie jest dniem roboczym, więc wycena nadal
    szuka wstecz i bierze kurs z ostatniego dnia publikacji: piątku 2026-11-27."""
    sobota = date(2026, 11, 28)
    monkeypatch.setattr(nbp, "_dzis", lambda: sobota)
    wynik = nbp.kurs_obowiazujacy("EUR", sobota, client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, [])))
    assert wynik.blad is None
    assert wynik.kurs == Decimal("4.4673")
    assert wynik.tabela == "231/A/NBP/2026"
    assert wynik.data_publikacji == _PIATEK


def test_kurs_obowiazujacy_swieto_w_dzien_roboczy_nie_odmawia(monkeypatch):
    """Środa 2026-11-11 to Święto Niepodległości: dzień roboczy według kalendarza, ale nie dzień publikacji.
    Brak tabeli tego dnia to zwykłe schodzenie wstecz, nie odmowa: bierzemy tabelę z wtorku 2026-11-10."""
    sroda = date(2026, 11, 11)
    monkeypatch.setattr(nbp, "_dzis", lambda: sroda)
    zapytania: list[str] = []
    tabele = {"2026-11-10": ("230/A/NBP/2026", {"EUR": "4.4001"})}
    wynik = nbp.kurs_obowiazujacy("EUR", sroda, client=httpx.Client(transport=_transport(tabele, zapytania)))
    assert wynik.blad is None
    assert wynik.kurs == Decimal("4.4001")
    assert wynik.tabela == "230/A/NBP/2026"
    assert wynik.data_publikacji == date(2026, 11, 10)
    dni = [u.split("/tables/A/")[1].split("/")[0] for u in zapytania]
    assert dni == ["2026-11-11", "2026-11-10"]


# --- uslugi: sklejka ze śladem w dzienniku ---------------------------------


def test_pobranie_zostawia_slad_w_dzienniku(conn, cfg, kontekst):
    wynik = uslugi_kursy.pobierz_kurs_nbp(
        cfg,
        conn,
        "EUR",
        _WTOREK,
        kontekst=kontekst,
        client=httpx.Client(transport=_transport(_TABELE_PRZYKLADU, [])),
    )
    assert wynik.blad is None
    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'"
    ).fetchone()
    assert wpis is not None, "dziennik jest dowodem tego, co program zaproponował"
    dane = json.loads(wpis[0])
    assert dane["waluta"] == "EUR"
    assert dane["tabela"] == "232/A/NBP/2026"
    assert dane["kurs"] == "4.4732"
    assert "zatwierdzenia" in dane["uwaga"]
    # Żadna tabela dokumentów niczego nie dostała: kurs bez zatwierdzenia
    # nie istnieje w księgach.
    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_blad_pobrania_nie_pisze_dziennika(conn, cfg, kontekst):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    wynik = uslugi_kursy.pobierz_kurs_nbp(
        cfg, conn, "EUR", _WTOREK, kontekst=kontekst, client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    assert wynik.blad is not None
    assert (
        conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'"
        ).fetchone()[0]
        == 0
    )


def test_zla_waluta_przez_usluge_odmawia(conn, cfg, kontekst):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_kursy.pobierz_kurs_nbp(cfg, conn, "EU1", _WTOREK, kontekst=kontekst)


# --- kolejka, worker, strona ------------------------------------------------


def test_rodzaj_kurs_nbp_ma_adapter_i_dekoder():
    assert rodzaje_workera.adapter("kurs_nbp_pobierz") is polecenia.pobierz_kurs_nbp
    argumenty = __import__("eliczydlo.uslugi.kolejka", fromlist=["argumenty"]).argumenty(
        "kurs_nbp_pobierz", {"waluta": "EUR", "na_dzien": "2026-12-01"}
    )
    assert argumenty == {"waluta": "EUR", "na_dzien": date(2026, 12, 1)}


def test_podsumowanie_kursu_dla_strony():
    linie = podsumuj(
        "kurs_nbp_pobierz",
        {
            "wynik": {
                "waluta": "EUR",
                "na_dzien": "2026-12-01",
                "kurs": "4.4732",
                "tabela": "232/A/NBP/2026",
                "data_publikacji": "2026-11-30",
                "kurs_do_wpisania": "4,4732",
            }
        },
    )
    assert "4,4732" in linie[0]
    assert "232/A/NBP/2026" in linie[0]
    # Zadanie jest asynchroniczne, a formularz da się
    # zmienić w międzyczasie — strona musi mówić, DLA KTOREGO dnia
    # liczono kurs, nie tylko datę publikacji tabeli.
    assert "dla zdarzenia z dnia 2026-12-01" in linie[0]
    assert "program sam niczego nie wpisuje" in linie[1]

    linie_bledu = podsumuj(
        "kurs_nbp_pobierz",
        {"wynik": {"waluta": "EUR", "na_dzien": "2026-12-01", "blad": "NBP nie odpowiada"}},
    )
    assert linie_bledu[0] == "NIE POBRANO kursu EUR na dzień 2026-12-01: NBP nie odpowiada"


# --- wiersz poleceń ---------------------------------------------------------

_NIP = NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{_NIP}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    from eliczydlo.__main__ import main

    return main(["--config", str(repo / "config.toml"), *argv])


def _bez_sieci(monkeypatch, transport: httpx.MockTransport) -> None:
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


def test_cli_kurs_nbp_wypisuje_propozycje_i_kod_zero(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _transport(_TABELE_PRZYKLADU, []))

    kod = _uruchom(repo, "kurs", "nbp", "EUR", "--data", "2026-12-01")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "4,4732" in wyjscie and "232/A/NBP/2026" in wyjscie
    assert "--kurs 4,4732 --tabela 232/A/NBP/2026" in wyjscie
    assert "propozycja" in wyjscie.lower() or "zatwierdzen" in wyjscie.lower()
    # Dowód w dzienniku podmiotu z configu repozytorium.
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        assert (
            polaczenie.execute(
                "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'"
            ).fetchone()[0]
            == 1
        )
    finally:
        polaczenie.close()


def test_cli_awaria_sieci_to_kod_jeden(repo, capsys, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    _bez_sieci(monkeypatch, httpx.MockTransport(handler))

    kod = _uruchom(repo, "kurs", "nbp", "EUR", "--data", "2026-12-01")

    assert kod == 1
    assert "NIE POBRANO" in capsys.readouterr().out


def test_cli_zla_waluta_to_kod_jeden_bez_sledu(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _transport(_TABELE_PRZYKLADU, []))

    kod = _uruchom(repo, "kurs", "nbp", "EURO1", "--data", "2026-12-01")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_cli_zla_data_to_kod_jeden(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _transport(_TABELE_PRZYKLADU, []))

    kod = _uruchom(repo, "kurs", "nbp", "EUR", "--data", "12.01.2026")

    assert kod == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out


# --- prawdziwa sieć (ręcznie: pytest -m siec_test) --------------------------


@pytest.mark.siec_test
def test_realne_api_nbp_ustalona_tabela_historyczna():
    """Tabela 232/A/NBP/2026, ogłoszona w poniedziałek poprzedzający
    `_WTOREK`, jest historyczna i stała: EUR 4,4732. Sprawdza realny
    kontrakt api.nbp.pl (kształt odpowiedzi, Decimal, schodzenie
    od wtorku do tabeli z poniedziałku)."""
    wynik = nbp.pobierz("EUR", _WTOREK)
    assert wynik.blad is None, f"api.nbp.pl nie odpowiedział: {wynik.blad}"
    assert wynik.tabela == "232/A/NBP/2026"
    assert wynik.data_publikacji == _PONIEDZIALEK
    assert wynik.kurs == Decimal("4.4732")
    assert wynik.kurs_do_wpisania == "4,4732"


def test_zapytanie_do_nbp_nie_trzyma_blokady_zapisu(conn, cfg, kontekst, tmp_path):
    """Pobranie kursu idzie poza transakcją: w czasie zapytania do NBP drugie połączenie
    do tej samej bazy może otworzyć transakcję zapisu. Przed poprawką `pobierz_kurs_nbp`
    trzymało `BEGIN IMMEDIATE` przez całe zapytanie i zapis z okna czekał, aż NBP odpowie.

    Ręcznie: EUR z tabeli 232/A/NBP/2026 to kurs 4,4732, w dzienniku ma być ten sam kurs.
    """
    bazowy = _transport(_TABELE_PRZYKLADU, [])
    zablokowane: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        inne = sqlite3.connect(tmp_path / "test.db", timeout=0.1)
        try:
            inne.execute("BEGIN IMMEDIATE")
            inne.execute("ROLLBACK")
        except sqlite3.OperationalError as blad:
            zablokowane.append(str(blad))
        finally:
            inne.close()
        return bazowy.handler(request)

    wynik = uslugi_kursy.pobierz_kurs_nbp(
        cfg,
        conn,
        "EUR",
        _WTOREK,
        kontekst=kontekst,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert zablokowane == []
    assert wynik.blad is None
    dane = json.loads(
        conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'kurs_nbp_pobrano'").fetchone()[0]
    )
    assert dane["kurs"] == "4.4732"
