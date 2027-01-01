"""Rejestracja drugiego składnika, kody zapasowe i polecenia konta strony.

Dane fikcyjne. Hasło i kody są tylko w tym pliku i nigdy nie trafiają do wyjścia.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyotp
import pytest

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import kody, konto, logowanie, polecenia, polityka, rejestracja, totp

TEN_SAM_CZAS = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
HASLO = "Fikcyjne-haslo-2027"
ADRES = "198.51.100.7"
KLUCZ_TOTP = bytes(range(32))
SKROT_SESJI = "skrot-sesji-testowej"
SRC = Path(__file__).resolve().parents[2]
CONFIG_TEST = '[strona]\nbaza_kont = "web.db"\norigin = "https://ksiegi.example"\nrp_id = "ksiegi.example"\n'


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _konto_z_sesja(conn: sqlite3.Connection) -> int:
    konto.zaloz(conn, "jan.kowalski", HASLO, teraz=TEN_SAM_CZAS)
    znalezione = konta.konto_po_loginie(conn, "jan.kowalski")
    assert znalezione is not None
    konta.zapisz_sesje(
        conn,
        skrot=SKROT_SESJI,
        konto_id=znalezione.id,
        stan="rejestracja",
        entity_id="fikcyjny-nip",
        csrf="c" * 32,
        teraz=TEN_SAM_CZAS,
        wygasa=TEN_SAM_CZAS + timedelta(hours=1),
    )
    return znalezione.id


def _dodaj_totp(conn: sqlite3.Connection, konto_id: int) -> tuple[str, ...]:
    sekret = totp.nowy_sekret()
    oczekujacy = totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret)
    return rejestracja.dodaj_totp(
        conn,
        klucz_totp=KLUCZ_TOTP,
        konto_id=konto_id,
        skrot_sesji=SKROT_SESJI,
        dane_sesji={"totp": oczekujacy},
        kod=pyotp.TOTP(sekret).at(TEN_SAM_CZAS),
        teraz=TEN_SAM_CZAS,
    )


def test_cztery_polecenia_konta_dzialaja_bez_importu_webowego(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text(CONFIG_TEST, encoding="utf-8")
    cfg = str(tmp_path / "config.toml")
    skrypt = (
        "import sys\n"
        "from eliczydlo.strona.logowanie import polecenia\n"
        f"haslo = {HASLO!r}\n"
        "czytaj = lambda prompt: haslo\n"
        f"cfg = {cfg!r}\n"
        "kody = [\n"
        "    polecenia.main(['konto-zaloz', 'jan.kowalski', '--config', cfg], czytaj_haslo=czytaj),\n"
        "    polecenia.main(['konto-odblokuj', 'jan.kowalski', '--config', cfg], czytaj_haslo=czytaj),\n"
        "    polecenia.main(['konto-zmien-haslo', 'jan.kowalski', '--config', cfg], czytaj_haslo=czytaj),\n"
        "    polecenia.main(['konto-resetuj-2fa', 'jan.kowalski', '--config', cfg], czytaj_haslo=czytaj),\n"
        "]\n"
        "print('KODY', kody)\n"
        "print('WEB', [m for m in sys.modules if m.startswith('eliczydlo.web')])\n"
    )
    srodowisko = {**os.environ, "PYTHONPATH": str(SRC)}
    wynik = subprocess.run(
        [sys.executable, "-c", skrypt],
        cwd=tmp_path,
        env=srodowisko,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert "KODY [0, 0, 0, 0]" in wynik.stdout
    assert "WEB []" in wynik.stdout
    assert HASLO not in wynik.stdout


def test_rejestracji_bez_skladnika_nie_da_sie_zakonczyc(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    with pytest.raises(Odmowa) as blad:
        rejestracja.zakoncz(baza, skrot_sesji=SKROT_SESJI, konto_id=konto_id)
    assert blad.value.komunikat == "Najpierw dodaj aplikację albo klucz."


def _kod_zapasowy(baza: sqlite3.Connection, konto_id: int, kod: str) -> logowanie.Wynik:
    rekord = konta.konto_po_id(baza, konto_id)
    assert rekord is not None
    klient = logowanie.Klient(adres=ADRES, klucz=polityka.klucz_adresu(ADRES))
    return logowanie.sprawdz_kod_zapasowy(baza, konto=rekord, kod=kod, klient=klient, teraz=TEN_SAM_CZAS)


def test_drugie_uzycie_kodu_zapasowego_jest_odrzucone(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    nowe = kody.nowe_kody()
    konta.zapisz_kody_zapasowe(baza, konto_id, kody.skroty(nowe))
    assert _kod_zapasowy(baza, konto_id, nowe[0]).konto_id == konto_id
    drugi = _kod_zapasowy(baza, konto_id, nowe[0])
    assert drugi.konto_id is None
    assert drugi.powod == "zle_drugi"


def test_zly_kod_zapasowy_nie_zuzywa_zadnego_kodu(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    nowe = kody.nowe_kody()
    konta.zapisz_kody_zapasowe(baza, konto_id, kody.skroty(nowe))
    assert _kod_zapasowy(baza, konto_id, "aaaaa-bbbbb").powod == "zle_drugi"
    assert len(konta.niezuzyte_kody_zapasowe(baza, konto_id)) == 10


def test_przerwany_zapis_nie_zostawia_skladnika_ani_kodow(
    baza: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    konto_id = _konto_z_sesja(baza)
    sekret = totp.nowy_sekret()
    oczekujacy = totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret)

    def padniecie(*_args: object, **_kwargs: object) -> bool:
        raise RuntimeError("przerwany zapis")

    monkeypatch.setattr(konta, "zmien_dane_sesji", padniecie)
    with pytest.raises(RuntimeError):
        rejestracja.dodaj_totp(
            baza,
            klucz_totp=KLUCZ_TOTP,
            konto_id=konto_id,
            skrot_sesji=SKROT_SESJI,
            dane_sesji={"totp": oczekujacy},
            kod=pyotp.TOTP(sekret).at(TEN_SAM_CZAS),
            teraz=TEN_SAM_CZAS,
        )
    assert konta.drugie_skladniki(baza, konto_id) == ()
    assert konta.niezuzyte_kody_zapasowe(baza, konto_id) == ()


def test_brak_sesji_wycofuje_skladnik_i_kody(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    konta.usun_sesje(baza, SKROT_SESJI)
    sekret = totp.nowy_sekret()
    oczekujacy = totp.zaszyfruj(KLUCZ_TOTP, konto_id, sekret)
    with pytest.raises(Odmowa) as blad:
        rejestracja.dodaj_totp(
            baza,
            klucz_totp=KLUCZ_TOTP,
            konto_id=konto_id,
            skrot_sesji=SKROT_SESJI,
            dane_sesji={"totp": oczekujacy},
            kod=pyotp.TOTP(sekret).at(TEN_SAM_CZAS),
            teraz=TEN_SAM_CZAS,
        )
    assert blad.value.kod == "strona.sesja_wygasla"
    assert konta.drugie_skladniki(baza, konto_id) == ()
    assert konta.niezuzyte_kody_zapasowe(baza, konto_id) == ()


def test_dodanie_totp_oddaje_kody_raz_i_zapisuje_tylko_skroty(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    nowe = _dodaj_totp(baza, konto_id)
    assert len(nowe) == 10
    assert all(kody.wyglada_na_kod(k) for k in nowe)
    assert len(konta.drugie_skladniki(baza, konto_id)) == 1
    zapisane = {skrot for _, skrot in konta.niezuzyte_kody_zapasowe(baza, konto_id)}
    assert len(zapisane) == 10
    assert not zapisane & set(nowe)


def test_drugi_skladnik_nie_pokazuje_kodow_ponownie(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    _dodaj_totp(baza, konto_id)
    assert _dodaj_totp(baza, konto_id) == ()


def test_zakoncz_z_skladnikiem_konczy_rejestracje(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    _dodaj_totp(baza, konto_id)
    rejestracja.zakoncz(baza, skrot_sesji=SKROT_SESJI, konto_id=konto_id)
    assert konta.sesja_po_skrocie(baza, SKROT_SESJI) is None


def test_zly_kod_z_aplikacji_to_odmowa_bez_zapisu(baza: sqlite3.Connection) -> None:
    konto_id = _konto_z_sesja(baza)
    oczekujacy = totp.zaszyfruj(KLUCZ_TOTP, konto_id, totp.nowy_sekret())
    with pytest.raises(Odmowa) as blad:
        rejestracja.dodaj_totp(
            baza,
            klucz_totp=KLUCZ_TOTP,
            konto_id=konto_id,
            skrot_sesji=SKROT_SESJI,
            dane_sesji={"totp": oczekujacy},
            kod="000000",
            teraz=TEN_SAM_CZAS,
        )
    assert blad.value.kod == "strona.totp_zly_kod"
    assert konta.drugie_skladniki(baza, konto_id) == ()


def test_zaloz_daje_link_wazny_15_minut(baza: sqlite3.Connection) -> None:
    link = konto.zaloz(baza, "jan.kowalski", HASLO, teraz=TEN_SAM_CZAS)
    assert link.wygasa - TEN_SAM_CZAS == timedelta(minutes=15)


def test_konto_juz_istniejace_podaje_polecenie_ktore_dziala(baza: sqlite3.Connection) -> None:
    konto.zaloz(baza, "jan.kowalski", HASLO, teraz=TEN_SAM_CZAS)
    with pytest.raises(Odmowa) as blad:
        konto.zaloz(baza, "jan.kowalski", HASLO, teraz=TEN_SAM_CZAS)
    assert "eliczydlo strona konto-resetuj-2fa LOGIN --config PLIK" in blad.value.co_dalej


def test_polecenia_konta_przyjmuja_skladnie_z_komunikatow(tmp_path: Path) -> None:
    # Odmowy i komunikaty wskazują te same polecenia, które program naprawdę przyjmuje (`strona <polecenie> LOGIN --config`)
    (tmp_path / "config.toml").write_text(CONFIG_TEST, encoding="utf-8")
    argv = ["jan.kowalski", "--config", str(tmp_path / "config.toml")]

    assert polecenia.main(["konto-zaloz", *argv], czytaj_haslo=lambda _prompt: HASLO) == 0
    assert polecenia.main(["konto-odblokuj", *argv]) == 0
    assert polecenia.main(["konto-resetuj-2fa", *argv]) == 0
    assert polecenia.main(["konto-zmien-haslo", *argv], czytaj_haslo=lambda _prompt: HASLO) == 0


def test_plik_kodow_zawiera_kody_i_nie_zawiera_hasla() -> None:
    nowe = kody.nowe_kody()
    tekst = kody.plik_kodow("jan.kowalski", nowe)
    for kod in nowe:
        assert kod in tekst
    assert HASLO not in tekst


def test_polecenie_konta_nie_wypisuje_hasla(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "config.toml").write_text(CONFIG_TEST, encoding="utf-8")
    kod = polecenia.main(
        ["konto-zaloz", "jan.kowalski", "--config", str(tmp_path / "config.toml")],
        czytaj_haslo=lambda _prompt: HASLO,
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert HASLO not in wyjscie
    assert "https://ksiegi.example/logowanie/link/" in wyjscie
