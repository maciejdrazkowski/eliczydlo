"""Poprawki z recenzji końcowej (koncowa-73), sprawdzane przez `main([...])`.

Każdy test bez poprawki jest czerwony: polecenie z parserem, które nie miało przekierowania, kończyło się
pomocą z kodem 0 i nie zmieniało bazy; rachunek VAT spółki dostawał odmowę z bramy PIT.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import postepowania as uslugi_postepowania
from tests.stare_fikstury import NIP_TESTOWY_SPOLKA, kontekst_testowy


@pytest.fixture
def spolka(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu spółki", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka poprawek koncowa-73",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )


def _wpis_zakonczony(spolka: inicjacja.WynikZalozenia) -> int:
    """Postępowanie zakończone decyzją 15.03.2027, zapisane usługą (ta sama, co CLI i okno). Decyzja kończy
    postępowanie, a nie kontrolę."""
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        kontekst = kontekst_testowy("rejestr kontroli podatkowej", nip=NIP_TESTOWY_SPOLKA)
        wpis = uslugi_postepowania.dodaj(
            conn,
            kontekst,
            rodzaj="postepowanie",
            organ="Urząd Skarbowy testowy",
            podatek="VAT",
            okres_od="2026-09",
            okres_do="2026-09",
            data_wszczecia="2027-03-01",
        )
        uslugi_postepowania.zakoncz(
            conn, kontekst, wpis_id=wpis, data_zakonczenia="2027-03-15", decyzja=True
        )
        return wpis
    finally:
        conn.close()


def test_anulowanie_zakonczenia_z_cli_zmienia_wiersz_w_bazie(spolka) -> None:
    """Przed poprawką `anuluj-zakonczenie` drukowało pomoc z kodem 0, a wiersz zostawał zakończony."""
    wpis = _wpis_zakonczony(spolka)

    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "postepowanie", "anuluj-zakonczenie", "--id", str(wpis), "--powod", "pomyłka",
    ])

    assert kod == 0
    conn = db.polacz(spolka.sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe WHERE id = ?", (wpis,)
        ).fetchone()
    finally:
        conn.close()
    assert (wiersz[0], wiersz[1]) == (None, 0)


def test_rachunek_vat_dziala_dla_spolki_z_o_o(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """Spółka z o.o. nie dostaje odmowy z bramy PIT: wnioski o przekazanie środków to VAT, który płaci spółka."""
    kod = main(["--config", str(spolka.plik_config), "podatki", "rachunek-vat", "wniosek-lista"])

    wynik = capsys.readouterr().out
    assert kod == 0
    assert "KPiR" not in wynik
    assert "Brak wniosków o przekazanie środków z rachunku VAT." in wynik


def test_nieobsluzone_polecenie_konczy_sie_kodem_roznym_od_zera(
    spolka, capsys: pytest.CaptureFixture[str]
) -> None:
    """`podatki` bez podpolecenia to rozpoznane polecenie bez obsługi: błąd z kodem różnym od 0."""
    kod = main(["--config", str(spolka.plik_config), "podatki"])

    assert kod != 0
    assert "nie ma obsługi" in capsys.readouterr().out


def test_samo_eliczydlo_bez_polecenia_drukuje_pomoc_z_kodem_zero(
    spolka, capsys: pytest.CaptureFixture[str]
) -> None:
    kod = main(["--config", str(spolka.plik_config)])

    assert kod == 0
    assert "usage" in capsys.readouterr().out


@pytest.fixture
def spolka_cywilna(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        tmp_path / "spolka_cywilna",
        kontekst=kontekst_testowy("założenie spółki cywilnej", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka cywilna poprawek koncowa-73",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_cywilna",
    )


def test_zaliczki_wspolnikow_z_zlym_miesiacem_odmawia_kodem_1(
    spolka_cywilna, capsys: pytest.CaptureFixture[str]
) -> None:
    """`2027-1` nie jest miesiącem RRRR-MM. Przed poprawką wypisywało „Brak zapisanych zaliczek” z kodem 0,
    czyli wyglądało jak poprawne, puste zestawienie."""
    kod = main(["--config", str(spolka_cywilna.plik_config), "spolka", "zaliczki", "lista", "--miesiac", "2027-1"])

    wynik = capsys.readouterr().out
    assert kod == 1
    assert "RRRR-MM" in wynik
    assert "Brak zapisanych zaliczek" not in wynik


def test_ordynacja_bez_podpolecenia_odmawia_kodem_niezerowym(spolka) -> None:
    """Grupa `ordynacja` wymaga podpolecenia: bez niego argparse kończy się błędem, a nie kodem 0."""
    with pytest.raises(SystemExit) as blad:
        main(["--config", str(spolka.plik_config), "ordynacja"])

    assert blad.value.code != 0
