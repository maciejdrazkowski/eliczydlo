"""Dowód, że `dialogi.pokaz_blad_domenowy`
przestaje wieszać bieg bezekranowy dzięki `zapadka_okien_bledu`
(`src/tests/conftest.py`).

Ten plik pokazuje TYLKO stronę „z zapadką działa" — jest stałym testem
regresyjnym w pakiecie. Strona „bez zapadki wisi" jest jednorazowym
pomiarem opisanym w wyniku V-7,
nie testem w tym pliku: stały test, który celowo wisi, blokowałby
każdy późniejszy bieg tego pliku, czyli dokładnie tę awarię, którą
zapadka ma usuwać.

Mechanizm, który to odtwarza produkcyjnie (zmierzony w tej sesji):
nieobsłużona trasa w atrapie HTTP -> `AssertionError` w wątku roboczym
-> `RouterBledow` -> `dialogi.pokaz_blad_domenowy` -> `QMessageBox.
exec` -> zagnieżdżona pętla zdarzeń bez nikogo, kto kliknie „OK".
Ten test woła `pokaz_blad_domenowy` bezpośrednio — to jest dokładnie
ta sama ostatnia mila (konstrukcja `QMessageBox` i `.exec`), więc
odtwarza ten sam zawis bez potrzeby budowania całego wątku i routera."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui import dialogi


def test_pokaz_blad_domenowy_nie_wisi_i_zapamietuje_wywolanie(qapp, zapadka_okien_bledu):
    dialogi.pokaz_blad_domenowy(None, ValueError("komunikat testowy V-7"))

    assert len(zapadka_okien_bledu) == 1
    wywolanie = zapadka_okien_bledu[0]
    assert wywolanie.tytul == "ValueError"
    assert wywolanie.tekst == "komunikat testowy V-7"


def test_pokaz_blad_krytyczny_tez_nie_wisi(qapp, zapadka_okien_bledu, tmp_path):
    """`pokaz_blad_krytyczny` (ścieżka `sys.excepthook`, nie sygnał `blad`)
    dzieli tę samą nazwę `QMessageBox` w globalsach `dialogi.py` — ta sama
    zapadka musi łapać obie funkcje tego modułu, inaczej połowa ochrony
    byłaby pozorna."""
    try:
        raise RuntimeError("awaria testowa V-7")
    except RuntimeError as wyjatek:
        dialogi.pokaz_blad_krytyczny(
            type(wyjatek), wyjatek, wyjatek.__traceback__, tmp_path / "log.txt"
        )

    assert len(zapadka_okien_bledu) == 1
    assert zapadka_okien_bledu[0].tytul == "Nieoczekiwany błąd"


def test_statyczne_qmessagebox_nie_wisza_druga_dziura_zapadki(qapp, zapadka_okien_bledu):
    """: dowód mutacyjny na drugą dziurę zapadki.

    Bez drugiej dziury `zapadka_okien_bledu` patchowałaby WYŁĄCZNIE
    `QMessageBox.exec` na prawdziwej instancji — cztery statyczne metody
    wygody (`.information`/`.warning`/`.critical`/`.question`, plus nieużyte
    dziś `.about`) budują WŁASNĄ instancję i wołają `.exec` na poziomie
    wiązania Shiboken, niewidocznym dla patcha w Pythonie. Zmierzone w
    zadaniu: ekran wołający `QMessageBox.information` bez
    WŁASNEGO, lokalnego monkeypatcha wieszał bieg bezekranowy identycznie
    jak `.exec` sprzed V-7 — zabity dopiero twardym `timeout` z zewnątrz.

    Ten test woła wszystkie pięć statycznych metod wprost, bez owijania w
    ekran — jeśli którakolwiek nie jest złapana, TEN test wisi (czerwony
    dopiero po zabiciu z zewnątrz), zamiast przejść. To jest dokładnie
    różnica, o którą prosiło zadanie: „test, który wisi, nie jest dowodem
    — jest tym samym problemem", więc dowodem jest to, że ten test w ogóle
    KOŃCZY SIĘ (i to szybko), a nie żadna dodatkowa asercja."""
    odp_info = QMessageBox.information(None, "Tytuł info", "Tekst info")
    odp_warn = QMessageBox.warning(None, "Tytuł warn", "Tekst warn")
    odp_crit = QMessageBox.critical(None, "Tytuł crit", "Tekst crit")
    odp_pyt = QMessageBox.question(None, "Tytuł pyt", "Tekst pyt")
    odp_about = QMessageBox.about(None, "Tytuł about", "Tekst about")

    assert odp_info == QMessageBox.StandardButton.Ok
    assert odp_warn == QMessageBox.StandardButton.Ok
    assert odp_crit == QMessageBox.StandardButton.Ok
    assert odp_pyt == QMessageBox.StandardButton.No  # bezpiecznik: nigdy Yes domyślnie
    assert odp_about is None

    assert len(zapadka_okien_bledu.statyczne) == 5
    metody = [w.metoda for w in zapadka_okien_bledu.statyczne]
    assert metody == ["information", "warning", "critical", "question", "about"]
    assert zapadka_okien_bledu.statyczne[0].tytul == "Tytuł info"
    assert zapadka_okien_bledu.statyczne[0].tekst == "Tekst info"

    # `.exec` (instancje) i statyczne to rozdzielone listy — statyczne
    # wywołania nie mieszają się do historii okien błędu domenowego.
    assert len(zapadka_okien_bledu) == 0
