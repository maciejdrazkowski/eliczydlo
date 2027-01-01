"""Moduły firmy liczone z cech, gdy `rdzen` nie jest w budowie, i zdanie o zakresie dowodu.

Firma i stara baza są fikcyjne, a pliki powstają w katalogu tymczasowym.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, operacje
from eliczydlo.przeniesienie.ladowanie import WynikLadowania
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC))

FIRMA_JDG_KPIR_SKALA = Firma(
    id="F01",
    nazwa="Firma Próbna",
    okresy=(
        OkresCech(
            Okno(date(2026, 1, 1), None),
            Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY),
        ),
    ),
)


class _KopiaAtrapa:
    def zamknij(self) -> None:
        return None


def test_brakujace_bez_rdzenia_czytaja_cechy_z_pliku_roboczego(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kopia = tmp_path / "stara.sqlite"
    config = tmp_path / "config.toml"
    nowa = tmp_path / "nowa.sqlite"
    robocze: list[Path] = []

    def otworz_kopie(_kopia: Path, _config: Path) -> _KopiaAtrapa:
        return _KopiaAtrapa()

    def ladowanie(_z: object, sciezka: Path, moduly: tuple[str, ...], _wybory: object, _zegar: object) -> WynikLadowania:
        # Budowa idzie tylko z `rdzen`, a plik roboczy ma być obok nowej bazy.
        assert moduly == ("rdzen",)
        robocze.append(sciezka)
        sciezka.write_bytes(b"")
        return WynikLadowania(sprawy=(), odmowy=(), przyjete=(), ostrzezenia=(), nieuzyte_wybory=())

    def firma_nowej(sciezka: Path) -> Firma:
        assert sciezka == robocze[0]
        assert sciezka.exists()
        return FIRMA_JDG_KPIR_SKALA

    monkeypatch.setattr(budowa, "otworz_kopie", otworz_kopie)
    monkeypatch.setattr(budowa, "_ladowanie", ladowanie)
    monkeypatch.setattr(budowa, "_firma_nowej", firma_nowej)

    wynik, _rdzen = budowa._brakujace_z_rdzenia(kopia, config, nowa, frozenset(), (), ZEGAR)

    # Firma na KPiR i skali potrzebuje kpir, pit i zus, a bez cech lista miała tylko moduły stałe.
    assert {"kpir", "pit", "zus"} <= set(wynik)
    assert "ryczalt" not in wynik
    assert not robocze[0].exists()
    assert not nowa.exists()


def test_zdanie_podaje_liczbe_porownanych_i_niesprawdzonych_tabel() -> None:
    raport = Raport(
        skrot="skrot",
        zgodny=True,
        pelny=False,
        brakujace_moduly=("kpir",),
        tabele=(),
        kontrole=(),
        sprawy=(),
        przyjete=(),
        pominiete=("umowa",),
        zmiany=(),
        ostrzezenia=(),
        niesprawdzone=("umowa",),
    )

    zdanie = operacje._zdanie_dowodu(raport)

    assert "Porównano tabel: 0, nie sprawdzono: 1." in zdanie
    assert "Niesprawdzone tabele: umowa." in zdanie
    assert "Dowód zgodny dla porównanych tabel" in zdanie


def test_zdanie_bez_niesprawdzonych_tabel_mowi_o_pelnej_zgodnosci() -> None:
    raport = Raport(
        skrot="skrot",
        zgodny=True,
        pelny=True,
        brakujace_moduly=(),
        tabele=(),
        kontrole=(),
        sprawy=(),
        przyjete=(),
        pominiete=(),
        zmiany=(),
        ostrzezenia=(),
    )

    zdanie = operacje._zdanie_dowodu(raport)

    assert zdanie == "Dowód zgodny, bez otwartych spraw."
