"""Okno i aktualizacja programu: menu „Sprawdź nową wersję", sprawdzenie
przy starcie z flagą configu i kopia przed aktualizacją.

Sieci tu nie ma — `httpx.Client` jest podmieniony na fabrykę z atrapą
transportu (ten sam wzorzec co w `test_cli_kontrahenci_rachunek.py`),
a okno zleca sprawdzenie przez prawdziwy `WatekBazy`, więc przechodzi
dokładnie tą drogą, którą przejdzie w programie."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
import tomlkit

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox

from eliczydlo import __version__
from eliczydlo.bledy import OknoError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import okno_glowne
from eliczydlo.gui.okno_glowne import (
    OknoGlowne,
    _KLUCZ_AKTUALIZACJA,
    _POL_AKTUALIZACJA,
    _POL_AKTUALIZACJA_KOPIA,
    _POL_AKTUALIZACJA_START,
    _POL_KSIEGA,
    _POL_PULPIT,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.aktualizacje import WynikSprawdzenia
from tests.conftest import NIP_TESTOWY

_TAG_NOWSZA = "v9.9.9"


def _wydanie(tag: str = _TAG_NOWSZA) -> dict[str, object]:
    return {
        "tag_name": tag,
        "name": f"eLiczydło {tag}",
        "html_url": f"https://github.com/maciejdrazkowski/eliczydlo/releases/tag/{tag}",
        "published_at": "2026-12-04T09:09:05Z",
        "draft": False,
        "prerelease": False,
    }


def _bez_sieci(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    oryginalny = httpx.Client

    def fabryka(*args: object, **kwargs: object) -> httpx.Client:
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", fabryka)


def _cfg(tmp_path, *, przy_starcie: bool = False) -> Konfiguracja:
    dane: dict[str, object] = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        # baza_danych i sekcja [backup]: kopia przed aktualizacją jest
        # realnym zrzutem, więc cfg okna musi ją umieć zrobić.
        "sciezki": {"eksport": "eksport", "baza_danych": "dane/k.db"},
        "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    if przy_starcie:
        dane["aktualizacja"] = {"sprawdzaj_przy_starcie": True}
    # Program nie startuje bez `config.toml` na dysku (`aplikacja.py` czyta go pierwszy), więc scena zapisuje ten
    # sam plik. Bez niego ekran firmy przy otwarciu okna zgłasza „konfiguracja.nieczytelny”.
    (tmp_path / "config.toml").write_text(tomlkit.dumps(dane), encoding="utf-8")
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _okno(
    qtbot,
    pomost_zadan,
    watek_gotowy,
    *,
    przy_starcie: bool = False,
    dodatkowe: tuple[object, ...] = (),
):
    cfg, watek = watek_gotowy
    if przy_starcie:
        # `watek_gotowy` stoi na cfg bez flagi; okno czyta flagę z tej samej
        # instancji, więc włączenie to dopisanie sekcji do dane_surowe.
        cfg.dane_surowe["aktualizacja"] = {"sprawdzaj_przy_starcie": True}
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA, *dodatkowe):
        okno = OknoGlowne(cfg, watek, stan)
        qtbot.addWidget(okno)
    return okno


def test_menu_ma_pozycje_sprawdz_nowa_wersje(qtbot, watek_gotowy, pomost_zadan):
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    assert _KLUCZ_AKTUALIZACJA in okno._naglowek.menu_uzytkownika.klucze()
    # Klucz pozostaje rozłączny z ekranami: pozycja nie przełącza stosu.
    assert _KLUCZ_AKTUALIZACJA not in okno._numer_ekranu


def test_pozycja_menu_zleca_sprawdzenie_i_pokazuje_aktualne(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Wykonanie biegnie przez PRAWDZIWY wątek bazy (z atrapą sieci):
    ta sama funkcja `polecenia.sprawdz_aktualizacje_programu`, którą woła
    konsola i strona."""
    _bez_sieci(
        monkeypatch,
        httpx.MockTransport(
            lambda request: httpx.Response(200, json=_wydanie("v0.1.0"))
        ),
    )
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    przed = len(zapadka_okien_bledu.statyczne)

    with pomost_zadan.czekaj_na(qtbot, _POL_AKTUALIZACJA):
        okno._naglowek.menu_uzytkownika.pozycja_wybrana.emit(_KLUCZ_AKTUALIZACJA)
    qtbot.waitUntil(
        lambda: "Program jest aktualny" in okno._naglowek.status.text(), timeout=3000
    )

    nowe = zapadka_okien_bledu.statyczne[przed:]
    assert len(nowe) == 1
    assert nowe[0].metoda == "information"
    assert __version__ in nowe[0].tekst


def test_pozycja_menu_awaria_sieci_pokazuje_komunikat_bez_wersji(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Porażka sprawdzenia jest komunikatem, nie oknem błędu domenowego:
    zapadka liczy ZERO okien `.exec` i jedno okno `warning`."""

    def _awaria(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności", request=request)

    _bez_sieci(monkeypatch, httpx.MockTransport(_awaria))
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    przed = len(zapadka_okien_bledu.statyczne)
    przed_exec = len(zapadka_okien_bledu)

    with pomost_zadan.czekaj_na(qtbot, _POL_AKTUALIZACJA):
        okno._naglowek.menu_uzytkownika.pozycja_wybrana.emit(_KLUCZ_AKTUALIZACJA)
    qtbot.waitUntil(
        lambda: len(zapadka_okien_bledu.statyczne) > przed, timeout=3000
    )

    nowe = zapadka_okien_bledu.statyczne[przed:]
    assert len(nowe) == 1
    assert nowe[0].metoda == "warning"
    assert "Nie udało się sprawdzić" in nowe[0].tekst
    assert len(zapadka_okien_bledu) == przed_exec, "awaria sieci nie może otwierać okna .exec"


def test_nowe_wydanie_przy_starcie_zostaje_na_pasku_bez_modala(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Start z flagą: sprawdzenie idzie, ale OKNO KOMUNIKATU się nie
    otwiera — modal na starcie kazałby go odklikać, zanim cokolwiek
    widać. Komunikat zostaje na pasku statusu (stan błędu nie wygasa)."""
    _bez_sieci(
        monkeypatch,
        httpx.MockTransport(lambda request: httpx.Response(200, json=_wydanie())),
    )
    przed = len(zapadka_okien_bledu.statyczne)
    przed_exec = len(zapadka_okien_bledu)
    okno = _okno(
        qtbot,
        pomost_zadan,
        watek_gotowy,
        przy_starcie=True,
        dodatkowe=(_POL_AKTUALIZACJA_START,),
    )
    qtbot.waitUntil(
        lambda: f"Dostępna nowa wersja {_TAG_NOWSZA}" in okno._naglowek.status.text(),
        timeout=3000,
    )
    assert len(zapadka_okien_bledu.statyczne) == przed, (
        "startowe sprawdzenie nie może otwierać modala"
    )
    assert len(zapadka_okien_bledu) == przed_exec, (
        "startowe sprawdzenie nie może otwierać modala przez .exec"
    )


def test_okno_zleca_sprawdzenie_ze_wlasna_wersja(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Okno dodaje do zlecenia swoją `__version__`. W trybie zdalnym zlecenie wykonuje serwer,
    więc bez tego argumentu porównano by wersję procesu serwera, a nie okna."""
    zebrane: list[object] = []

    def atrapa(cfg, conn, *, kontekst, wersja_okna=None):
        zebrane.append(wersja_okna)
        return WynikSprawdzenia(
            lokalna=wersja_okna,
            najnowsza=__version__,
            nazwa_wydania=None,
            adres=None,
            opublikowana=None,
            jest_nowa=False,
            blad=None,
        )

    monkeypatch.setattr(okno_glowne.polecenia, "sprawdz_aktualizacje_programu", atrapa)
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)

    with pomost_zadan.czekaj_na(qtbot, _POL_AKTUALIZACJA):
        okno._sprawdz_aktualizacje(przy_starcie=False)
    qtbot.waitUntil(lambda: zebrane != [], timeout=3000)

    assert zebrane == [__version__]


def test_blad_sprawdzenia_przy_starcie_zostaje_w_pasku_bez_okna(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Start bez połączenia z serwerem (tryb zdalny): usługa odmawia zapisem, a odmowa ma zostać
    w pasku statusu. Okno błędu na starcie blokowałoby otwarcie programu, a wersja nie jest do pracy."""
    wywolania: list[tuple[object, ...]] = []
    monkeypatch.setattr(okno_glowne, "pokaz_blad_domenowy", lambda *a, **k: wywolania.append(a))
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)

    okno._blad_sprawdzenia_startowego(
        _POL_AKTUALIZACJA_START,
        OknoError(
            "Okno nie ma połączenia z serwerem i pracuje tylko do odczytu.",
            kod="okno.tylko_do_odczytu",
        ),
    )

    assert wywolania == []
    assert (
        "Sprawdzenie nowej wersji się nie powiodło: Okno nie ma połączenia z serwerem"
        in okno._naglowek.status.text()
    )


def test_bez_flagi_start_nie_zleca_sprawdzenia(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Domyślnie (bez `[aktualizacja] sprawdzaj_przy_starcie`) okno nie
    łączy się z niczym: id `_POL_AKTUALIZACJA_START` w ogóle nie powstaje.
    Zwiad wisi na `_sprawdz_aktualizacje`, bo zlecenie biegnie w wątku
    bazy i wyścig z listą wyników pomostu mógłby zezłomić słabszą
    asercję."""
    wolania: list[bool] = []
    monkeypatch.setattr(
        OknoGlowne,
        "_sprawdz_aktualizacje",
        lambda self, *, przy_starcie: wolania.append(przy_starcie),
    )
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    assert wolania == [], "okno bez flagi nie ma prawa sprawdzać aktualizacji przy starcie"
    assert all(
        id_p != _POL_AKTUALIZACJA_START for id_p, _ in pomost_zadan.wyniki
    ), "okno bez flagi nie ma prawa zlecać sprawdzenia przez wątek bazy"
    assert _KLUCZ_AKTUALIZACJA not in okno._numer_ekranu


def test_wynik_rzeczny_okno_ofiaruje_kopie_przed_aktualizacja(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Ręczny przebieg „jest nowa wersja" -> klik „Zrób kopię przed
    aktualizacją" -> PRAWDZIWY zrzut w dane/backup."""
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    wynik = WynikSprawdzenia(
        lokalna=__version__,
        najnowsza=_TAG_NOWSZA,
        nazwa_wydania=f"eLiczydło {_TAG_NOWSZA}",
        adres="https://github.com/maciejdrazkowski/eliczydlo/releases/tag/v9.9.9",
        opublikowana="2026-12-04T09:09:05Z",
        jest_nowa=True,
        blad=None,
    )
    # Zapadka globalna łapie `.exec` i odpowiada `Ok`; klikamy PRZYCISK
    # KOPII podmieniając `clickedButton` (pierwszy dodany przycisk).
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: self.buttons()[0])

    with pomost_zadan.czekaj_na(qtbot, _POL_AKTUALIZACJA_KOPIA):
        okno._pokaz_wynik_aktualizacji(wynik, przy_starcie=False)
    qtbot.waitUntil(
        lambda: "Kopia przed aktualizacją zrobiona." in okno._naglowek.status.text(),
        timeout=3000,
    )

    zrzuty = list((okno._cfg.katalog_glowny / "dane" / "backup").glob("*.db"))
    assert len(zrzuty) == 1, "przycisk kopii ma zrobić PRAWDZIWY zrzut"
    # Końcowy komunikat o kopii poszło oknem informacyjnym.
    assert any(
        "Kopia przed aktualizacją" in w.tytul for w in zapadka_okien_bledu.statyczne
    )


def test_kopia_przed_aktualizacja_wypisuje_zrzut_skasowany_przez_retencje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Kopia przed aktualizacją, po której retencja skasowała stary zrzut: okno informacyjne podaje jego nazwę,
    tak jak CLI `aktualizacja kopia`. Retencję podmieniamy na jej wynik (jej warunki są w
    `test_uslugi_backup_retencja.py`), więc test mierzy tylko komunikat. Przed poprawką komunikat nie zawierał nazwy."""
    from eliczydlo.uslugi import backup as uslugi_backup

    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    wynik = WynikSprawdzenia(
        lokalna=__version__,
        najnowsza=_TAG_NOWSZA,
        nazwa_wydania=f"eLiczydło {_TAG_NOWSZA}",
        adres="https://github.com/maciejdrazkowski/eliczydlo/releases/tag/v9.9.9",
        opublikowana="2026-12-04T09:09:05Z",
        jest_nowa=True,
        blad=None,
    )
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: self.buttons()[0])
    monkeypatch.setattr(uslugi_backup, "usuniete_przez_retencje", lambda conn, command_id: ["stary-zrzut.db"])

    with pomost_zadan.czekaj_na(qtbot, _POL_AKTUALIZACJA_KOPIA):
        okno._pokaz_wynik_aktualizacji(wynik, przy_starcie=False)
    qtbot.waitUntil(
        lambda: "Kopia przed aktualizacją zrobiona." in okno._naglowek.status.text(),
        timeout=3000,
    )

    komunikaty = [w.tekst for w in zapadka_okien_bledu.statyczne if w.tytul == "Kopia przed aktualizacją"]
    assert komunikaty and "stary-zrzut.db" in komunikaty[0]


def test_wynik_rzeczny_zamkniecie_okna_nie_zleca_kopii(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Zamknięcie okna wyniku bez przycisku kopii nie zleca niczego:
    kopia jest decyzją właściciela, nie skutkiem obejrzenia informacji."""
    okno = _okno(qtbot, pomost_zadan, watek_gotowy)
    wynik = WynikSprawdzenia(
        lokalna=__version__,
        najnowsza=_TAG_NOWSZA,
        nazwa_wydania=None,
        adres=None,
        opublikowana=None,
        jest_nowa=True,
        blad=None,
    )
    # Zapadka globalna odpowiada `Ok`; `clickedButton` bez patcha zwraca
    # None — żaden przycisk nie został naciśnięty. Szpieg na funkcji zlecenia,
    # a nie lista wyników pomostu: wynik zlecenia wraca z wątku roboczego
    # później, więc lista byłaby pusta nawet po zleceniu.
    zlecone: list[str] = []
    monkeypatch.setattr(
        OknoGlowne,
        "_zrob_kopie_przed_aktualizacja",
        lambda self, wersja: zlecone.append(wersja),
    )
    okno._pokaz_wynik_aktualizacji(wynik, przy_starcie=False)
    assert zlecone == [], "zamknięcie okna wyniku nie ma prawa zlecić kopii"
