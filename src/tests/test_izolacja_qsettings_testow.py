"""Strażnik zapadki, która pilnuje, żeby bieg testów nie pisał po
PRAWDZIWYCH preferencjach właściciela (`conftest.py`, fixture
`_qsettings_poza_ustawieniami_wlasciciela`).

Powód, dla którego ten plik istnieje osobno, jest zmierzony: zapadka
stała w `conftest.py` i przez cały ten czas NIE
DZIAŁAŁA, a nikt tego nie widział, bo nikt jej nie mierzył. Składała się
z `QSettings.setDefaultFormat(IniFormat)` + `setPath` i kończyła
zdaniem „przekierowują cały mechanizm". Wydruk z żywego obiektu w biegu
pytest mówił co innego:

    defaultFormat: Format.IniFormat
    StanAplikacji fileName: \\HKEY_CURRENT_USER\\Software\\kowalski.example\\eliczydlo-gui
    StanAplikacji format: Format.NativeFormat

`QSettings::setDefaultFormat` rządzi w Qt 6 wyłącznie konstruktorem
`QSettings(QObject *parent)`, a `gui/stan_aplikacji.py` używa
dwuargumentowego `QSettings(organizacja, aplikacja)` — tego zdania nie
widać w kodzie zapadki i dlatego trzeba je tu przypilnować testem, a nie
komentarzem.

Skutek, gdyby ten plik czerwienił: `_czyste_qsettings` woła `.clear`
przed i po KAŻDYM z ponad 2400 testów bramki, więc bieg testów kasuje
rok podatkowy i środowisko KSeF wybrane przez właściciela w prawdziwym
programie — cicho, bez jednej linii wyjścia.

Nie jest to test GUI: nie buduje okna ani ekranu, tylko pyta zapadkę o
to, czego obiecuje. Stąd brak `qtbot`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from pathlib import Path

from eliczydlo.gui.stan_aplikacji import StanAplikacji

#: Rok, którego żaden człowiek nie wpisze sobie w Ustawieniach i którego
#: nie ma w żadnym innym teście — gdyby wyciekł do magazynu natywnego,
#: ma być rozpoznawalny co do jednego wpisu.
ROK_ZNACZNIK = 2087
NIP = "1122003017"


def test_stan_aplikacji_pisze_do_pliku_pod_tmp_a_nie_do_rejestru_wlasciciela(
    _qsettings_poza_ustawieniami_wlasciciela: Path,
) -> None:
    """Zapadka `conftest.py` ma przekierować magazyn TEGO obiektu, którego
    używa program — a nie osobnego, zbudowanego jawnie w teście.

    Trzy pytania, bo dwa pierwsze przechodziły także w układzie zepsutym:
    format, ścieżka i to, czy zapis NAPRAWDĘ ląduje w pliku pod
    katalogiem tymczasowym."""
    stan = StanAplikacji(2026, "test", entity_id=NIP)
    ustawienia = stan._ustawienia

    nazwa_pliku = ustawienia.fileName()
    assert not nazwa_pliku.upper().startswith("\\HKEY"), (
        f"`StanAplikacji` pisze do rejestru Windows ({nazwa_pliku}) — bieg "
        "testów kasuje wtedy preferencje właściciela przez `.clear()` w "
        "`_czyste_qsettings`"
    )

    katalog = _qsettings_poza_ustawieniami_wlasciciela
    assert katalog in Path(nazwa_pliku).parents, (
        f"magazyn testowy ({nazwa_pliku}) leży poza katalogiem tymczasowym "
        f"biegu ({katalog})"
    )

    # Sam format i ścieżka nie wystarczą za dowód: liczy się, czy wartość
    # zapisana przez program pojawia się w TYM pliku.
    stan.rok_podatkowy = ROK_ZNACZNIK
    ustawienia.sync()
    assert str(ROK_ZNACZNIK) in Path(nazwa_pliku).read_text(encoding="utf-8"), (
        "rok zapisany przez `StanAplikacji` nie trafił do pliku, który "
        "zapadka wskazała jako magazyn testowy"
    )
