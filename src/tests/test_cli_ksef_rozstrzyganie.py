"""Pokrycie CLI dla `ksef proby`, `ksef rozstrzygnij` i
`ksef rozstrzygnij-recznie` (`eliczydlo/__main__.py`).

Logika rozstrzygania ma własne testy w `test_ksef_rozstrzygnij.py` —
tam sprawdzane są usługi (`ksef.rozstrzygnij`, `uslugi.ksef`). Tu
sprawdzana jest wyłącznie POWŁOKA: czy handler CLI parsuje argumenty,
woła właściwą usługę, wypisuje to, co obiecuje help, i kończy się
właściwym kodem wyjścia — bo to od kodu wyjścia zależy, czy skrypt
wołający `python -m eliczydlo` zorientuje się, że coś poszło nie tak.

Testy jadą przez `main(argv)`, tak jak właściciel. Sieć jest zawsze
zaślepiona: `httpx.Client` podmieniany jest na wersję z
`httpx.MockTransport` (ten sam wzorzec co w
`test_cli_kontrahenci_rachunek.py`), a uwierzytelnienie KSeF —
na stałą sesję-atrapę (ten sam wzorzec co w `test_ksef_rozstrzygnij.py`).
Otwarte próby wysyłki są zasiewane wprost do bazy (INSERT), nie przez
`faktury.wystaw` — `wystaw` wznawia NAJSTARSZY niedokończony szkic
roku, więc dwóch NIEZALEŻNYCH otwartych prób nie dałoby się nim
odtworzyć bez najpierw zamykania pierwszej."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_KSEF_NUMBER = "1122003017-20260825-ABCDEF000000-A1"
#: XML zasianej faktury i jego skrót: KSeF w metadanych podaje ten sam skrót, więc rozstrzygnięcie uznaje fakturę.
_XML_ZASIEWU = b"<Faktura>test rozstrzygania CLI</Faktura>"
_SKROT_XML_ZASIEWU = base64.b64encode(hashlib.sha256(_XML_ZASIEWU).digest()).decode("ascii")


class _SesjaMock:
    """Namiastka `ksef.auth.SesjaKSeF` — te testy sprawdzają CLI, nie
    łańcuch XAdES (ten ma własne testy w `test_ksef_auth.py`)."""

    naglowek_autoryzacji = {"Authorization": "Bearer MOCK"}
    #: Realna `SesjaKSeF` niesie to pole od — pusta krotka tu,
    #: ostrzeżenie o sekrecie ma własne testy w `test_ksef_auth.py`.
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        f'[sekrety]\nzrodlo = "dpapi"\nkatalog = "{(tmp_path / "sekrety-nieistniejace").as_posix()}"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[ksef.srodowiska.test]\nbase_url = "https://mock-ksef.test/api/v2"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zasiej_probe(
    repo: Path,
    *,
    numer: str,
    godzin_temu: float = 0.0,
) -> tuple[int, int]:
    """Wstawia wprost do bazy fakturę 'robocza' i jej otwartą próbę
    wysyłki — stan, w jakim `faktury.wystaw` zostawia bazę po
    przerwaniu połączenia w trakcie żądania do KSeF. Zwraca
    `(faktura_id, proba_id)`."""
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    nr_w_roku = int(numer.rsplit("/", 1)[-1])
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
             sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
             tryb_vat, netto, vat, brutto, status, tryb_wystawienia)
        VALUES (?, 2026, ?, '2026-08-25', '2026-08-25', ?, '1111111111',
                'Gmina Testowa', 'ul. Urzędowa 5, 00-002 Testowo',
                'zwolniony_113', '500.00', '0.00', '500.00', 'robocza',
                'online')
        """,
        (numer, nr_w_roku, NIP_TESTOWY),
    )
    assert kursor.lastrowid is not None
    faktura_id = kursor.lastrowid
    rozpoczeto = (
        datetime.now(timezone.utc) - timedelta(hours=godzin_temu)
    ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    kursor2 = conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
        "VALUES (?, 'test', ?)",
        (faktura_id, rozpoczeto),
    )
    assert kursor2.lastrowid is not None
    proba_id = kursor2.lastrowid
    sciezka_xml = repo / "dane" / f"faktura-{faktura_id}.xml"
    sciezka_xml.write_bytes(_XML_ZASIEWU)
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka_xml), faktura_id))
    conn.commit()
    conn.close()
    return faktura_id, proba_id


def _stan_faktury(repo: Path, faktura_id: int) -> sqlite3.Row:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    conn.close()
    return wiersz


def _mock_metadanych(monkeypatch, faktury: list[dict]) -> None:
    """Podmienia uwierzytelnienie KSeF na sesję-atrapę i `httpx.Client`
    na wersję, która odpowiada wyłącznie na zapytanie o metadane —
    dokładnie ten zestaw sieciowych zależności, którego dotyka
    `ksef.rozstrzygnij.rozstrzygnij` wołane bez jawnego `http=`
    (czyli tak, jak woła je CLI)."""
    monkeypatch.setattr(
        ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *_a, **_k: _SesjaMock()
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(200, json={"invoices": faktury, "hasMore": False})
        raise AssertionError(
            f"Test nie miał zaślepić {request.method} {request.url.path}"
        )

    transport = httpx.MockTransport(handler)
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)


# --- ksef proby ---


def test_proby_bez_otwartych_wypisuje_komunikat_i_konczy_zerem(repo, capsys):
    kod = _uruchom(repo, "ksef", "proby")
    assert kod == 0
    assert (
        "Brak nierozstrzygniętych prób wysyłki do KSeF."
        in capsys.readouterr().out
    )


def test_proby_z_dwiema_otwartymi_pokazuje_obie_i_podpowiedz(repo, capsys):
    _, proba_id_1 = _zasiej_probe(repo, numer="FV/2026/1")
    _, proba_id_2 = _zasiej_probe(repo, numer="FV/2026/2")

    kod = _uruchom(repo, "ksef", "proby")
    assert kod == 0

    wyjscie = capsys.readouterr().out
    assert "Nierozstrzygnięte próby wysyłki do KSeF: 2" in wyjscie
    assert "FV/2026/1" in wyjscie
    assert "FV/2026/2" in wyjscie
    assert f"ksef rozstrzygnij --proba {proba_id_1}" in wyjscie
    assert f"ksef rozstrzygnij --proba {proba_id_2}" in wyjscie


# --- ksef rozstrzygnij ---


def test_rozstrzygnij_doszla(repo, capsys, monkeypatch):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1")
    _mock_metadanych(
        monkeypatch,
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": NIP_TESTOWY},
                "invoiceHash": _SKROT_XML_ZASIEWU,
            }
        ],
    )

    kod = _uruchom(repo, "ksef", "rozstrzygnij", "--proba", str(proba_id))
    assert kod == 0

    wyjscie = capsys.readouterr().out
    assert "JEST w KSeF" in wyjscie
    assert _KSEF_NUMBER in wyjscie

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "przyjeta"
    assert stan["nr_ksef"] == _KSEF_NUMBER


def test_rozstrzygnij_nie_doszla(repo, capsys, monkeypatch):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1", godzin_temu=2)
    _mock_metadanych(monkeypatch, [])

    kod = _uruchom(repo, "ksef", "rozstrzygnij", "--proba", str(proba_id))
    assert kod == 0

    wyjscie = capsys.readouterr().out
    assert "NIE MA w KSeF" in wyjscie

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "robocza"
    assert stan["nr_ksef"] is None


def test_rozstrzygnij_nieistniejacej_proby_konczy_sie_bledem_bez_tracebacku(
    repo, capsys
):
    kod = _uruchom(repo, "ksef", "rozstrzygnij", "--proba", "9999")
    assert kod != 0

    wyjscie = capsys.readouterr()
    assert "BŁĄD" in wyjscie.out
    assert "9999" in wyjscie.out
    assert "Traceback" not in wyjscie.err


# --- ksef rozstrzygnij-recznie ---


def test_rozstrzygnij_recznie_doszla_z_nr_ksef(repo, capsys):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1")

    kod = _uruchom(
        repo,
        "ksef",
        "rozstrzygnij-recznie",
        "--proba",
        str(proba_id),
        "--doszla",
        "--nr-ksef",
        _KSEF_NUMBER,
        "--potwierdzam",
        "--uzasadnienie",
        "Sprawdziłem w aplikacji KSeF 27.08.2026, faktura widoczna.",
    )
    assert kod == 0

    wyjscie = capsys.readouterr().out
    assert "faktura JEST w KSeF" in wyjscie
    assert _KSEF_NUMBER in wyjscie
    assert "RĘCZNE" in wyjscie

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "przyjeta"
    assert stan["nr_ksef"] == _KSEF_NUMBER


def test_rozstrzygnij_recznie_nie_doszla(repo, capsys):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1")

    kod = _uruchom(
        repo,
        "ksef",
        "rozstrzygnij-recznie",
        "--proba",
        str(proba_id),
        "--nie-doszla",
        "--potwierdzam",
        "--uzasadnienie",
        "Nie ma jej w aplikacji KSeF.",
    )
    assert kod == 0

    wyjscie = capsys.readouterr().out
    assert "faktury NIE MA w KSeF" in wyjscie

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "robocza"
    assert stan["nr_ksef"] is None


def test_rozstrzygnij_recznie_doszla_bez_nr_ksef_jest_odmowa(repo, capsys):
    _, proba_id = _zasiej_probe(repo, numer="FV/2026/1")

    kod = _uruchom(
        repo,
        "ksef",
        "rozstrzygnij-recznie",
        "--proba",
        str(proba_id),
        "--doszla",
        "--potwierdzam",
        "--uzasadnienie",
        "widziałem w aplikacji KSeF",
    )
    assert kod == 1

    wyjscie = capsys.readouterr()
    assert "BŁĄD" in wyjscie.out
    assert "numeru KSeF" in wyjscie.out
    assert "Traceback" not in wyjscie.err


# --- ksef rozstrzygnij: KSeF nie zna faktury, a próba jest za świeża (karencja 30 min) ---


def _stan_proby(repo: Path, proba_id: int) -> sqlite3.Row:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT zakonczono_ts, wynik FROM proba_wysylki_ksef WHERE id = ?",
        (proba_id,),
    ).fetchone()
    conn.close()
    return wiersz


def test_rozstrzygnij_za_swieza_proba_zostaje_otwarta_i_konczy_sie_kodem_2(
    repo, capsys, monkeypatch
):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1", godzin_temu=0)
    _mock_metadanych(monkeypatch, [])

    kod = _uruchom(repo, "ksef", "rozstrzygnij", "--proba", str(proba_id))
    assert kod == 2

    wyjscie = capsys.readouterr()
    assert "NIE ROZSTRZYGNIĘTO stanu faktury FV/2026/1." in wyjscie.out
    assert "Nic nie zostało zmienione" in wyjscie.out
    assert "NIE MA w KSeF" not in wyjscie.out
    assert "JEST w KSeF" not in wyjscie.out
    assert "Traceback" not in wyjscie.err

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "robocza"
    assert stan["nr_ksef"] is None
    proba = _stan_proby(repo, proba_id)
    assert proba["zakonczono_ts"] is None
    assert proba["wynik"] is None


# --- ksef rozstrzygnij-recznie: bez --potwierdzam polecenie odmawia i nic nie zapisuje ---


@pytest.mark.parametrize(
    "stan_argv",
    [
        pytest.param(["--nie-doszla"], id="nie-doszla"),
        pytest.param(["--doszla", "--nr-ksef", _KSEF_NUMBER], id="doszla"),
    ],
)
def test_rozstrzygnij_recznie_bez_potwierdzenia_odmawia_i_nic_nie_zmienia(
    repo, capsys, stan_argv
):
    faktura_id, proba_id = _zasiej_probe(repo, numer="FV/2026/1")

    kod = _uruchom(
        repo,
        "ksef",
        "rozstrzygnij-recznie",
        "--proba",
        str(proba_id),
        *stan_argv,
        "--uzasadnienie",
        "Sprawdziłem w aplikacji KSeF.",
    )
    assert kod == 1

    wyjscie = capsys.readouterr()
    assert "BŁĄD" in wyjscie.out
    assert "--potwierdzam" in wyjscie.out
    assert "Zapisano ręczne" not in wyjscie.out
    assert "Traceback" not in wyjscie.err

    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "robocza"
    assert stan["nr_ksef"] is None
    assert _stan_proby(repo, proba_id)["zakonczono_ts"] is None



_NR_RECZNY_CLI = "1122003017-20260826-0A1B2C3D4E5F-7B"


def _wyslana_bez_numeru_cli(repo) -> int:
    faktura_id, _proba_id = _zasiej_probe(repo, numer="FV/2026/1")
    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = NULL WHERE id = ?", (faktura_id,))
    conn.commit()
    conn.close()
    return faktura_id


def test_wpisz_numer_zapisuje_numer_wyslanej_bez_numeru(repo, capsys):
    faktura_id = _wyslana_bez_numeru_cli(repo)

    kod = _uruchom(repo, "ksef", "wpisz-numer", "--faktura-id", str(faktura_id), "--nr-ksef", _NR_RECZNY_CLI)

    assert kod == 0
    assert _NR_RECZNY_CLI in capsys.readouterr().out
    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "przyjeta"
    assert stan["nr_ksef"] == _NR_RECZNY_CLI


def test_wpisz_numer_odmawia_przepisanego_numeru_i_nic_nie_zmienia(repo, capsys):
    faktura_id = _wyslana_bez_numeru_cli(repo)

    kod = _uruchom(repo, "ksef", "wpisz-numer", "--faktura-id", str(faktura_id), "--nr-ksef", _NR_RECZNY_CLI[:-1] + "C")

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    stan = _stan_faktury(repo, faktura_id)
    assert stan["status"] == "wyslana"
    assert stan["nr_ksef"] is None
