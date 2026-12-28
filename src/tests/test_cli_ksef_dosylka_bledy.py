"""`ksef dosylka` z wiersza poleceń — obsługa wyjątków domenowych.

Do tej zmiany `_polecenie_ksef_dosylka` nie łapał ŻADNEGO wyjątku z
`uslugi.ksef.dosylka_i_eksportuj` — odmowy `KsefError` z kodami
`ksef.dosylka`, `ksef.nierozstrzygnieta_wysylka` i
`ksef.numer_ksef_juz_nadany` dochodziły do właściciela firmy jako surowy
traceback zamiast czytelnego `BŁĄD: ...`. Zachowanie samej `dosylka
_i_eksportuj` jest już pokryte w `test_ksef_dosylka.py`; tu mierzymy
WYŁĄCZNIE CLI — że wołanie `main` łapie każdy z trzech wyjątków, drukuje
jego treść i zwraca kod 1, zamiast pozwolić mu wylecieć z `main`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KsefError

from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.conftest import NIP_TESTOWY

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
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path

def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])

@pytest.mark.parametrize(
    "wyjatek",
    [
        KsefError("faktura FV/2026/7 ma już numer KSeF 9999", kod="ksef.numer_ksef_juz_nadany"),
        KsefError("próba wysyłki faktury FV/2026/7 nierozstrzygnięta", kod="ksef.nierozstrzygnieta_wysylka"),
        KsefError("plik XML faktury FV/2026/7 nie istnieje na dysku", kod="ksef.dosylka"),
    ],
    ids=["numer_ksef_juz_nadany", "nierozstrzygnieta_wysylka", "dosylka"],
)
def test_wyjatek_domenowy_konczy_sie_bledem_a_nie_tracebackiem(repo, capsys, monkeypatch, wyjatek):
    def _rzuc(*args, **kwargs):
        raise wyjatek

    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", _rzuc)

    kod = _uruchom(repo, "ksef", "dosylka")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD" in wydruk
    assert str(wyjatek) in wydruk

def test_brak_faktur_offline_dziala_jak_dotad(repo, capsys):
    """Regres na ścieżkę bez błędu — baza świeżo zmigrowana nie ma żadnej
    faktury offline czekającej na dosłanie."""
    assert _uruchom(repo, "ksef", "dosylka") == 0
    assert "Brak faktur w trybie offline" in capsys.readouterr().out


def test_dosylka_odrzucona_przez_ksef_konczy_sie_kodem_1(repo, capsys, monkeypatch):
    """Odrzucenie faktury w dosyłce zapisuje się w bazie, ale kod wyjścia musi to pokazać: skrypt, który
    widzi 0, nie wystawi zastępczej. Przed poprawką dosyłka zwracała 0. Kwota nie dotyczy."""
    from types import SimpleNamespace

    from eliczydlo.uslugi import ksef as uslugi_ksef

    dosylka = SimpleNamespace(
        numer="FV/2026/9", faktura_id=9, nr_ksef=None, status="odrzucona",
        powod_odrzucenia="błędny NIP nabywcy", powod_pominiecia=None, ostrzezenia_bezpieczenstwa=(),
        storno_nieudane=None,
    )
    pozycja = SimpleNamespace(
        dosylka=dosylka, nadrobienie=False, wizualizacja=uslugi_ksef.OdswiezenieWizualizacji(),
        blad_domkniecia=None, blad_eksportu=None, brak_wpisu_kpir=False, brak_dekretu=False,
        kolumna_juz_wypelniona=None, uzupelniono_teraz=False, kpir_wpis_id=None, eksport=None,
    )
    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", lambda *a, **k: [pozycja])

    assert _uruchom(repo, "ksef", "dosylka") == 1
    wydruk = capsys.readouterr().out
    assert "ODRZUCONA przez KSeF: błędny NIP nabywcy" in wydruk


def test_odrzucona_z_bledem_eksportu_wypisuje_polecenie_a_nie_kolumne_3(repo, capsys, monkeypatch):
    """Y16-07. Faktura odrzucona przy dosyłce, której eksport po odrzuceniu padł: kod 1, wydruk podaje przyczynę
    i polecenia eksportu. Zdania o kolumnie 3 być nie może, bo odrzucona faktura nie ma numeru KSeF do nadrobienia.
    Przed poprawką błąd idzie w `blad_domkniecia`, a pozycja bez numeru KSeF nie wypisuje nic o eksporcie."""
    from types import SimpleNamespace

    from eliczydlo.uslugi import ksef as uslugi_ksef

    dosylka = SimpleNamespace(
        numer="FV/2026/10", faktura_id=10, nr_ksef=None, status="odrzucona",
        powod_odrzucenia="błędny NIP nabywcy", powod_pominiecia=None, ostrzezenia_bezpieczenstwa=(),
        storno_nieudane=None,
    )
    zdanie = (
        "pliki eksportu po odrzuceniu nie zostały odświeżone (OSError: zajęty). "
        "Uruchom `kpir eksportuj ksiega --rok 2026` oraz `rejestr-vat eksportuj-sprzedaz`."
    )
    pozycja = SimpleNamespace(
        dosylka=dosylka, nadrobienie=False, wizualizacja=uslugi_ksef.OdswiezenieWizualizacji(),
        blad_domkniecia=None, blad_eksportu=zdanie, brak_wpisu_kpir=False, brak_dekretu=False,
        kolumna_juz_wypelniona=None, uzupelniono_teraz=False, kpir_wpis_id=None, eksport=None,
    )
    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", lambda *a, **k: [pozycja])

    assert _uruchom(repo, "ksef", "dosylka") == 1
    wydruk = capsys.readouterr().out
    assert "kpir eksportuj ksiega --rok 2026" in wydruk
    assert "rejestr-vat eksportuj-sprzedaz" in wydruk
    assert "zajęty" in wydruk
    assert "kolumna 3 KPiR NIE uzupełniona" not in wydruk
