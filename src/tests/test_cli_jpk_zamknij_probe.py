"""`jpk zamknij-probe` z wiersza poleceń: ta sama funkcja adaptera co okno i strona.

Zamknięcie nierozstrzygniętej próby wysyłki to zmiana, której nie da się cofnąć
jednym ruchem (kolejna wysyłka za ten okres może dać drugą deklarację), więc CLI
odmawia bez `--potwierdzam-odrzucenie` i bez otwartej próby."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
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
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zamknij(repo: Path, *dodatkowe: str) -> int:
    return _uruchom(repo, "jpk", "zamknij-probe", "--okres", "2026-08", "--srodowisko", "test", *dodatkowe)


def test_zamkniecie_bez_potwierdzenia_odmawia_i_nie_otwiera_bazy(repo: Path, capsys):
    kod = _zamknij(repo)

    assert kod == 1
    assert "--potwierdzam-odrzucenie" in capsys.readouterr().out
    assert not (repo / "dane" / "k.db").exists()


def test_zamkniecie_bez_otwartej_proby_odmawia(repo: Path, capsys):
    # Pierwsze wywołanie z potwierdzeniem tworzy bazę (migracje) i nie znajduje próby do zamknięcia.
    kod = _zamknij(repo, "--potwierdzam-odrzucenie")

    assert kod == 1
    assert "Nie ma nierozstrzygniętej próby" in capsys.readouterr().out


def test_zamkniecie_otwartej_proby_oznacza_ja_odrzucona_i_zostawia_wpis_w_dzienniku(repo: Path, capsys):
    assert _zamknij(repo, "--potwierdzam-odrzucenie") == 1
    capsys.readouterr()
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        polaczenie.execute(
            "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
            "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
            "VALUES ('2026-08', 'JPK_V7M_2026-08.xml', '0', '0', '0', '0', '0', '0')"
        )
        polaczenie.execute(
            "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
            "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()

    kod = _zamknij(repo, "--potwierdzam-odrzucenie")

    assert kod == 0, capsys.readouterr().out
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        wynik = polaczenie.execute("SELECT wynik FROM proba_wysylki_jpk WHERE okres = '2026-08'").fetchone()
        wpisy = polaczenie.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'"
        ).fetchone()[0]
    finally:
        polaczenie.close()
    assert wynik[0] == "odrzucone"
    assert wpisy == 1
def test_dopytanie_bez_otwartej_proby_odmawia_z_komunikatem(repo: Path, capsys):
    kod = _uruchom(repo, "jpk", "dopytaj-status", "--okres", "2026-08", "--srodowisko", "test")

    assert kod == 1
    assert "Nie ma nierozstrzygniętej próby" in capsys.readouterr().out
