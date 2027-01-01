"""Sprawdzenie rachunku dostawcy z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel — nie przez funkcje domenowe. Sprawdzany jest przede wszystkim
KOD WYJŚCIA, bo to on decyduje, czy polecenie da się wpiąć w skrypt
przelewów: `0` znaczy „wolno zapłacić", `1` — „nie wolno albo nie
wiadomo". Awaria sieci musi dać `1` tak samo jak odmowa; gdyby dawała `0`,
skrypt przelewowy przepuściłby przelew, którego nikt nie sprawdził.

Sieci tu nie ma: `httpx.Client` jest na czas testu podmieniony na wersję z
`httpx.MockTransport` (ten sam wzorzec odpowiedzi Ministerstwa Finansów co
w `test_biala_lista_rachunek.py`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import httpx
import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK = "61 1090 1014 0000 0712 1981 2874"
_REQUEST_ID = "MF-CLI-0001"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_fakture_zakupu(repo: Path, brutto: str = "18450.00", numer: str = "FZ/1") -> int:
    """Faktura zakupu wprost w bazie — test sprawdza powłokę, nie import
    z KSeF, więc droga, którą faktura tam trafiła, jest tu bez znaczenia."""
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP_DOSTAWCY, NIP_TESTOWY, brutto, brutto),
    )
    conn.commit()
    id_faktury = int(kursor.lastrowid)
    conn.close()
    return id_faktury


def _odpowiedz_mf(odpowiedz: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": odpowiedz,
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _awaria_sieci() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z wykazpodatnikowvat.mf.gov.pl", request=request)

    return httpx.MockTransport(handler)


def _transport_liczacy(zapytania: list[httpx.Request]) -> httpx.MockTransport:
    """Odpowiedź TAK, ale każde żądanie do wykazu trafia też do `zapytania`: test widzi, czy MF w ogóle pytano."""

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(request)
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": "TAK",
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _bez_sieci(monkeypatch, transport: httpx.MockTransport) -> None:
    """Podmienia `httpx.Client` na wersję z transportem testowym.

    CLI nie ma (i nie powinno mieć) parametru na wstrzyknięcie klienta —
    właściciel go nigdy nie poda. Podmieniana jest więc fabryka klienta,
    czyli dokładnie to jedno miejsce, w którym `kontrahenci.bialalista`
    sięga po sieć."""
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


def test_rachunek_w_wykazie_konczy_sie_kodem_zero(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _odpowiedz_mf("TAK"))

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", _NIP_DOSTAWCY, "--rachunek", _RACHUNEK, "--data", "2026-08-27",
    )

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "figuruje w wykazie MF" in wyjscie
    assert _REQUEST_ID in wyjscie, "identyfikator zapytania to dowód sprawdzenia"


def test_rachunek_spoza_wykazu_konczy_sie_kodem_jeden_i_instrukcja(repo, capsys, monkeypatch):
    """Kod `1` zatrzymuje skrypt przelewowy, a wypisany komunikat daje
    właścicielowi wykonalny krok — sam zakaz zostawiłby go z fakturą do
    zapłacenia i bez decyzji."""
    _bez_sieci(monkeypatch, _odpowiedz_mf("NIE"))

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", _NIP_DOSTAWCY, "--rachunek", _RACHUNEK, "--data", "2026-08-27",
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "ZAW-NR" in wyjscie
    assert "7 dni" in wyjscie
    assert "art. 22p" in wyjscie
    # Odpowiedzialność solidarna to art. 117ba § 1; § 3 pkt 2 służy
    # wyłącznie zawiadomieniu ZAW-NR. Zawiadomienie składa się do
    # naczelnika właściwego dla PŁATNIKA (art. 22p ust. 4 pkt 1 PIT),
    # nie dla wystawcy.
    assert "art. 117ba § 1" in wyjscie
    assert "art. 117ba § 3 pkt 2" in wyjscie
    assert "dla podatnika, który dokonał zapłaty" in wyjscie
    assert "WYSTAWCY" not in wyjscie


def test_awaria_sieci_konczy_sie_kodem_jeden(repo, capsys, monkeypatch):
    """Program nie ma prawa udawać, że sprawdzenie się odbyło. Brak
    odpowiedzi to nie zgoda na przelew."""
    _bez_sieci(monkeypatch, _awaria_sieci())

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", _NIP_DOSTAWCY, "--rachunek", _RACHUNEK,
    )

    assert kod == 1
    assert "NIE UDAŁO SIĘ" in capsys.readouterr().out


def test_do_zaplaty_podaje_gotowa_komende_sprawdzenia(repo, capsys):
    id_faktury = _zasiej_fakture_zakupu(repo)

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0

    wyjscie = capsys.readouterr().out
    assert "FZ/1" in wyjscie
    assert "Dostawca sp. z o.o." in wyjscie
    assert _NIP_DOSTAWCY in wyjscie
    assert "18450,00 zł" in wyjscie
    assert "2026-08-20" in wyjscie
    assert (
        f"kontrahenci sprawdz-rachunek --nip {_NIP_DOSTAWCY} --faktura {id_faktury}"
        in wyjscie
    ), "komenda ma być gotowa do skopiowania, nie do złożenia z ręki"



def test_do_zaplaty_podaje_tytul_przelewu_z_numerem_ksef(repo, capsys):
    """Numer KSeF w tytule przelewu za fakturę ustrukturyzowaną jest
    obowiązkiem od 1.01.2027 (art. 108g ustawy o VAT), więc lista
    „do zapłaty" podaje gotowy tytuł do przepisania w banku, złożony tą
    samą funkcją, której używa dopasowanie wyciągu (reguła twarda 4)."""
    _zasiej_fakture_zakupu(repo)

    assert _uruchom(repo, "kontrahenci", "do-zaplaty", "--data", "2027-01-04") == 0

    wyjscie = capsys.readouterr().out
    assert "tytuł przelewu: Za fakturę FZ/1; nr KSeF KSEF-FZ/1" in wyjscie
    # Firma nie ma kartoteki statusu VAT w tej bazie, więc program nie wie, czy art. 108g obowiązuje.
    assert "Nie wiadomo, czy art. 108g ustawy o VAT obowiązuje" in wyjscie

def test_do_zaplaty_oznacza_fakture_ponizej_progu(repo, capsys):
    """Faktura 14 999,99 zł jest na liście bez obowiązku sprawdzenia: próg 15 000 zł to tylko oznaczenie,
    bo art. 108g ustawy o VAT progu nie ma, a `do_zaplaty` nie odsiewa faktur po kwocie."""
    _zasiej_fakture_zakupu(repo, brutto="14999.99", numer="FZ/2")

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0
    wyjscie = capsys.readouterr().out
    assert "FZ/2" in wyjscie
    assert "Do 15 000 zł: sprawdzenie rachunku nieobowiązkowe" in wyjscie


def test_sprawdzenie_z_numerem_faktury_zdejmuje_ja_z_listy(repo, capsys, monkeypatch):
    """Pełna droga właściciela: `do-zaplaty` -> sprawdzenie -> `do-zaplaty`.
    Dowód zostaje w bazie: lista sprawdzeń się skraca, a `do-zaplaty` pokazuje datę sprawdzenia — bez żadnego
    znacznika „odhaczone" wpisywanego ręcznie."""
    id_faktury = _zasiej_fakture_zakupu(repo)
    _bez_sieci(monkeypatch, _odpowiedz_mf("TAK"))

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", _NIP_DOSTAWCY, "--rachunek", _RACHUNEK,
        "--faktura", str(id_faktury), "--kwota", "18450.00",
    )
    assert kod == 0
    capsys.readouterr()

    assert _uruchom(repo, "kontrahenci", "do-zaplaty") == 0
    assert f"ostatnie pozytywne sprawdzenie rachunku {date.today().isoformat()}" in capsys.readouterr().out

    conn = db.polacz(repo / "dane" / "k.db")
    assert [f.faktura_zakupu_id for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)] == []
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM weryfikacja_rachunku").fetchone()
    conn.close()
    assert wiersz["faktura_zakupu_id"] == id_faktury
    assert wiersz["kwota_transakcji"] == "18450.00"


def test_niepoprawna_kwota_nie_udaje_sprawdzenia(repo, capsys, monkeypatch):
    """Literówka w kwocie ma zatrzymać polecenie PRZED zapytaniem — inaczej
    dowód sprawdzenia zapisałby się z kwotą, której nikt nie podał. Transport liczy żądania: przy złej kwocie
    wykaz nie jest pytany, a `weryfikacja_rachunku` nie dostaje wiersza."""
    id_faktury = _zasiej_fakture_zakupu(repo)
    zapytania: list[httpx.Request] = []
    _bez_sieci(monkeypatch, _transport_liczacy(zapytania))

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", _NIP_DOSTAWCY, "--rachunek", _RACHUNEK, "--faktura", str(id_faktury), "--kwota", "osiemnaście",
    )

    assert kod == 1
    assert "Niepoprawna kwota" in capsys.readouterr().err
    assert zapytania == []
    conn = sqlite3.connect(repo / "dane" / "k.db")
    liczba = conn.execute("SELECT COUNT(*) FROM weryfikacja_rachunku").fetchone()[0]
    conn.close()
    assert liczba == 0


def test_rachunek_innego_dostawcy_odmawia_bez_zapytania_i_zapisu(repo, capsys, monkeypatch):
    """Scenariusz z recenzji: `--nip` innego dostawcy przy fakturze FZ/1 dostawcy 1111111111. Przed poprawką wykaz
    odpowiadał TAK, kod wyjścia 0, a dowód zdejmował fakturę z listy. Teraz kod 1, komunikat z NIP-em sprzedawcy,
    zero zapytań do wykazu i zero wierszy."""
    id_faktury = _zasiej_fakture_zakupu(repo)
    zapytania: list[httpx.Request] = []
    _bez_sieci(monkeypatch, _transport_liczacy(zapytania))

    kod = _uruchom(
        repo, "kontrahenci", "sprawdz-rachunek",
        "--nip", "2222222222", "--rachunek", _RACHUNEK,
        "--faktura", str(id_faktury), "--kwota", "18450.00", "--data", "2026-08-27",
    )

    assert kod == 1
    assert "NIP 2222222222 nie jest sprzedawcą faktury" in capsys.readouterr().out
    assert zapytania == []
    conn = sqlite3.connect(repo / "dane" / "k.db")
    liczba = conn.execute("SELECT COUNT(*) FROM weryfikacja_rachunku").fetchone()[0]
    conn.close()
    assert liczba == 0
