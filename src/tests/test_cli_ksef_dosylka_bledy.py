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


def test_dosylka_lista_na_pustej_bazie_nic_nie_wysyla(repo, capsys, monkeypatch):
    """`ksef dosylka --lista` wypisuje faktury czekające na dosłanie i nie woła KSeF: na świeżej bazie to pusta lista."""

    def _bez_sieci(*args, **kwargs):
        raise AssertionError("--lista nie może łączyć się z KSeF")

    monkeypatch.setattr("eliczydlo.uslugi.ksef.dosylka_i_eksportuj", _bez_sieci)
    assert _uruchom(repo, "ksef", "dosylka", "--lista") == 0
    assert "Brak faktur w trybie offline czekających na dosłanie." in capsys.readouterr().out


def test_dosylka_faktura_spoza_listy_odmawia_przed_siecia(repo, capsys, monkeypatch):
    """`--faktura` z id, którego nie ma na liście dosyłki, kończy się kodem 1 i komunikatem, zanim cokolwiek pójdzie do KSeF."""

    def _bez_sieci(*args, **kwargs):
        raise AssertionError("odmowa musi nastąpić przed KSeF")

    monkeypatch.setattr("eliczydlo.ksef.auth.uwierzytelnij", _bez_sieci)
    assert _uruchom(repo, "ksef", "dosylka", "--faktura", "424242") == 1
    assert "Faktura 424242 nie czeka na dosłanie." in capsys.readouterr().out
@pytest.mark.parametrize("flaga", ["brak_wpisu_kpir", "brak_dekretu"])
def test_przyjeta_bez_wpisu_kpir_albo_dekretu_konczy_sie_kodem_1(repo, capsys, monkeypatch, flaga):
    """Faktura przyjęta przez KSeF, ale bez wpisu w KPiR albo bez dekretu, nie jest udaną dosyłką:
    księga jej nie ma, więc skrypt musi zobaczyć kod 1. Przed poprawką warunek kodu wyjścia
    sprawdzał tylko odrzucenie, pominięcie, nadrobienie, domknięcie i eksport, więc zwracał 0."""
    from types import SimpleNamespace

    from eliczydlo.uslugi import ksef as uslugi_ksef

    dosylka = SimpleNamespace(
        numer="FV/2026/10", faktura_id=10, nr_ksef="FAKE-KSEF-0010", status="przyjeta",
        powod_odrzucenia=None, powod_pominiecia=None, ostrzezenia_bezpieczenstwa=(),
        storno_nieudane=None,
    )
    pozycja = SimpleNamespace(
        dosylka=dosylka, nadrobienie=False, wizualizacja=uslugi_ksef.OdswiezenieWizualizacji(),
        blad_domkniecia=None, blad_eksportu=None, brak_wpisu_kpir=False, brak_dekretu=False,
        kolumna_juz_wypelniona=None, uzupelniono_teraz=False, kpir_wpis_id=None, eksport=None,
    )
    setattr(pozycja, flaga, True)
    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", lambda *a, **k: [pozycja])

    assert _uruchom(repo, "ksef", "dosylka") == 1


def test_miesiac_wypisuje_id_do_karty(repo, capsys, monkeypatch):
    """Każdy wiersz `faktury miesiac` niesie id, bo `faktury panel --id` i `ksef dosylka --faktura` nie mają innego sposobu, żeby je znaleźć."""
    from eliczydlo.uslugi import sprzedaz_widok as sw

    wiersz = sw.WierszSprzedazy(
        faktura_id=7, numer="FV/2026/6", data="2026-11-16", nabywca="Fundacja", kwota_tekst="4 674,00 zł",
        stan_tekst="komplet", waga="zwykla", filtry=("wszystkie",), czynnosci=(),
    )
    liczniki = sw.Liczniki(wszystkie=1, zaliczki=0, do_zalatwienia=0, po_terminie=0)
    wynik = sw.SprzedazMiesiaca(okres="2026-11", wiersze=(wiersz,), liczniki=liczniki)
    monkeypatch.setattr("eliczydlo.klienci.polecenia.pobierz_sprzedaz_miesiaca", lambda *a, **k: wynik)
    assert _uruchom(repo, "faktury", "miesiac", "--okres", "2026-11") == 0
    assert "id=7" in capsys.readouterr().out
