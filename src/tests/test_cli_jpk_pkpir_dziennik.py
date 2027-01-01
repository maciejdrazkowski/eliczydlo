"""JPK_PKPiR wygenerowany Z TERMINALA zostawia ślad w dzienniku zdarzeń.

Drugie drzwi do tej samej dziury. `gui.polecenia.generuj_jpk_pkpir`
przestawiono na `uslugi.jpk.generuj_pkpir` wcześniej (patrz
`test_uslugi_jpk_pkpir_dziennik.py`), ale polecenie `jpk pkpir --rok`
wołało `jpk.pkpir.generuj` wprost jeszcze po tamtej naprawie. Plik XML —
ten sam, który idzie na żądanie do urzędu skarbowego — powstawał więc bez
ani jednego wiersza mówiącego, że powstał, o ile zamówiono go z wiersza
poleceń.

Domknięcie jednej drogi i zostawienie drugiej jest gorsze niż nie
domknięcie żadnej: daje złudzenie, że ślad jest kompletny, a właśnie na
kompletności śladu opiera się jego wartość dowodowa. Kontrola nie pyta
„czy zwykle zapisujecie", tylko „gdzie jest wpis dla TEGO pliku".

Testy sprawdzają SKUTEK w bazie, nie fakt wywołania funkcji.
`jpk.pkpir.generuj` niczego do bazy nie zapisuje — pisze wyłącznie plik —
więc reguła 1 testu architektury (rozpoznaje mutację po bloku
`core.transakcja.transakcja`) tego nie łapie i nie ma tu nic do
wzmocnienia poza sprawdzeniem wprost."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db, dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot
from tests.test_jpk_pkpir import _zapisz_config_pkpir

_ROK = 2026


def _rok_z_samym_remanentem(conn: sqlite3.Connection) -> None:
    """Najmniejszy rok, dla którego JPK_PKPiR w ogóle się generuje i
    przechodzi walidację XSD — ten sam scenariusz, którego używa test
    strony okiennej."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=_ROK, data_spisu=date(2026, 7, 14), wartosc=Decimal("1000.00")
    )
    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=_ROK, data_spisu=date(2026, 12, 31), wartosc=Decimal("200.00")
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Katalog z `config.toml` i zasiloną bazą pod ścieżką z configu.

    CLI otwiera bazę SAMO, po `--config` — dlatego test nie może podać
    połączenia, tylko musi zostawić bazę tam, gdzie CLI jej poszuka."""
    sciezka_config = _zapisz_config_pkpir(tmp_path)
    polaczenie = db.polacz(tmp_path / "dane" / "eliczydlo.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rok_z_samym_remanentem(polaczenie)
    polaczenie.close()
    return sciezka_config


def _dziennik(sciezka_config: Path) -> list[sqlite3.Row]:
    polaczenie = db.polacz(sciezka_config.parent / "dane" / "eliczydlo.db")
    try:
        return list(dziennik.wpisy(polaczenie, encja="jpk_pkpir"))
    finally:
        polaczenie.close()


def test_generacja_pkpir_z_terminala_zostawia_wpis_w_dzienniku(repo: Path, capsys):
    assert main(["--config", str(repo), "jpk", "pkpir", "--rok", str(_ROK)]) == 0

    wpisy = _dziennik(repo)
    assert len(wpisy) == 1, (
        "Plik JPK_PKPiR powstał z terminala, a dziennik zdarzeń o nim nie wie "
        "— po latach nie da się odtworzyć, co poszło do urzędu."
    )
    wpis = wpisy[0]
    assert wpis["operacja"] == "generacja_jpk_pkpir"

    # Podmiot: wpis ma należeć do firmy, w której imieniu działano.
    # `uslugi.wejscie.operacja` porównuje kopertę z wierszem `podmiot` i
    # bez zgodności nie dopuściłaby do zapisu — tu sprawdzamy, że CLI
    # buduje kopertę z NIP-em z configu, a nie z byle czym.
    assert wpis["entity_id"] == NIP_TESTOWY

    # Źródło i powód: to jest cały ślad intencji. `source` odróżnia
    # terminal od okna, `reason` mówi, co człowiek kazał zrobić.
    assert wpis["source"] == "cli"
    assert wpis["reason"] == f"jpk pkpir generuj za rok {_ROK}"

    dane_po = json.loads(wpis["dane_po"])
    assert dane_po["rok"] == _ROK
    assert Path(dane_po["plik_wynikowy"]["sciezka"]).is_file(), (
        "wpis ma opisywać plik, który NAPRAWDĘ powstał — inaczej dziennik "
        "kłamie w drugą stronę"
    )

    assert "JPK_PKPiR za 2026 zapisany" in capsys.readouterr().out


def test_podglad_nie_jest_zdarzeniem(repo: Path):
    """Granica, którą trzeba było postawić świadomie.

    `--podglad` nie zapisuje pliku i niczego nie wysyła — liczy kwoty na
    ekran. Sam odczyt nie jest zdarzeniem: wpis do dziennika przy każdym
    zerknięciu zasypałby ślad tym, co się nie wydarzyło, i utrudnił
    znalezienie tego, co się wydarzyło."""
    assert (
        main(["--config", str(repo), "jpk", "pkpir", "--rok", str(_ROK), "--podglad"])
        == 0
    )

    assert _dziennik(repo) == []


def test_kolejne_generacje_daja_osobne_command_id(repo: Path):
    """Jedno polecenie użytkownika — jedna koperta.

    Gdyby `command_id` był wspólny dla dwóch wywołań, dziennik zlepiłby
    dwa różne zdarzenia w jedno i nie dałoby się powiedzieć, który plik
    poszedł do urzędu."""
    main(["--config", str(repo), "jpk", "pkpir", "--rok", str(_ROK)])
    main(["--config", str(repo), "jpk", "pkpir", "--rok", str(_ROK)])

    wpisy = _dziennik(repo)
    assert len(wpisy) == 2
    assert wpisy[0]["command_id"] != wpisy[1]["command_id"]
