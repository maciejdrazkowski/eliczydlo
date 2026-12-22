"""Zupełność kolejki.

Operacja jest sieciowa, gdy adapter z `klienci/polecenia.py` sam albo
przez dowolną wołaną funkcję pakietu (także metody klas, które tworzy)
wywołuje `httpx.<cokolwiek>` albo `core.backup._rclone_uruchom`, albo
przekazuje dalej funkcję, która to robi (`_PRZEKAZANE_ZALEZNOSCI`).
Lista NIE jest wpisana ręcznie: każda taka funkcja musi mieć rodzaj w
kolejce, bo strona nie ma sieci i sama jej nie wykona.

Stan zgadza się z: `wykonaj_ksef_pull`,
`wystaw_fakture`, `rozstrzygnij_probe_ksef`, `wyslij_jpk_v7m`,
`sprawdz_kontrahenta`, `sprawdz_rachunek_dostawcy`,
`wyslij_kopie_do_celow`, a `rozstrzygnij_probe_ksef_recznie` jest
lokalna. `backup pliki` wchodzi przez adapter `wyslij_pliki_do_celow`.

MUTACJA-DOWOD: usunięcie `"kontrahent_sprawdz"` z
`worker.rodzaje.ADAPTERY` czerwieni
`test_kazdy_adapter_sieciowy_ma_rodzaj_w_kolejce` (brak
`sprawdz_kontrahenta`) i `test_trzy_listy_rodzajow_sa_rowne`.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
import types
from functools import cache

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kolejka
from eliczydlo.worker import rodzaje
from tests import test_parytet_cli as parytet

Klucz = tuple[str, str]

#: Argumenty adapterów, których kolejka świadomie nie przyjmuje: klient HTTP
#: i SMTP oraz zegar (`teraz`) wstrzykiwane w testach; worker bierze zegar
#: systemowy, a połączenie SMTP buduje sama usługa. (Kwotę kolejka przyjmuje
#: jako napis typu `kwota`, a dane faktury jako napisy formularza —
#: `faktura_wystaw`.)
_ARGUMENTY_POZA_KOLEJKA = frozenset({"client", "http", "klient", "teraz"})

#: Argumenty adaptera, których konkretny rodzaj kolejki świadomie nie niesie, z powodem. Wyjątek
#: dotyczy jednego rodzaju, nie nazwy w każdym adapterze.
_POZA_KOLEJKA_RODZAJU: dict[str, frozenset[str]] = {
    # Okno w trybie zdalnym woła adapter wprost z własną wersją (`wersja_okna`), bez kolejki.
    # Strona i CLI zlecają bez niej i wtedy porównuje się wersję procesu wykonującego.
    "aktualizacja_sprawdz": frozenset({"wersja_okna"}),
    # Strona planu (`wystaw_plan`) nie ma pola przypadku offline; okno i CLI podają go wprost.
    "faktura_wystaw_z_planu": frozenset({"offline_przypadek"}),
}

#: Adaptery sieciowe wołane przez okno z gotowym wywołaniem zwrotnym, którego
#: JSON nie unosi (`wystaw_fakture` dostaje `zbuduj_dane`). Przez kolejkę
#: idzie ich odpowiednik z napisami formularza — wskazany tu razem z
#: powodem; test sprawdza, że ten odpowiednik jest w `ADAPTERY` i naprawdę
#: woła tamten adapter.
_ADAPTERY_WOLANE_PRZEZ_ODPOWIEDNIK: dict[str, str] = {
    "wystaw_fakture": "wystaw_fakture_z_formularza",
    "wystaw_zaliczke_lub_rozliczenie": "wystaw_zaliczke_z_formularza",
    "koryguj_fakture": "koryguj_fakture_z_formularza",
    "zadekretuj_fakture_zakupu": "zadekretuj_fakture_zakupu_z_formularza",
}

#: Adaptery, które przekazują funkcję sieciową dalej jako wartość parametru (np. `pobierz_kurs=kurs_obowiazujacy`),
#: a usługa woła ją przez ten parametr. Detektor widzi tylko wołania rozwiązywalne po nazwie, więc takiej drogi
#: nie zobaczy. Wpis wskazuje przekazaną funkcję; test sprawdza, że ona sama sięga sieci i że adapter ją przekazuje.
_PRZEKAZANE_ZALEZNOSCI: dict[Klucz, Klucz] = {
    (polecenia.__name__, "wycen_zobowiazania_walutowe"): ("eliczydlo.kursy.nbp", "kurs_obowiazujacy"),
}


@cache
def _krok(klucz: Klucz) -> tuple[str | None, tuple[Klucz, ...]]:
    obiekt = parytet._obiekt(klucz)
    try:
        drzewo = ast.parse(textwrap.dedent(inspect.getsource(obiekt)))
    except (OSError, TypeError):
        return None, ()
    importy = parytet._importy(drzewo)
    znacznik: str | None = None
    nastepne: list[Klucz] = []
    for wezel in ast.walk(drzewo):
        if (
            isinstance(wezel, ast.Attribute)
            and isinstance(wezel.value, ast.Name)
            and wezel.value.id == "smtplib"
            and wezel.attr in ("SMTP", "SMTP_SSL")
        ):
            # SMTP jest połączeniem sieciowym jak httpx: bez tego znacznika
            # adapter e-maila wyglądałby na lokalny i kolejka nie żądałaby
            # dla niego rodzaju. Liczy się samo sięgnięcie po klasę, bo program
            # wybiera ją do zmiennej (z proxy albo bez) i dopiero potem woła.
            znacznik = znacznik or f"smtplib.{wezel.attr}"
        if not isinstance(wezel, ast.Call):
            continue
        cel = wezel.func
        if (
            isinstance(cel, ast.Attribute)
            and isinstance(cel.value, ast.Name)
            and cel.value.id == "httpx"
        ):
            znacznik = znacznik or f"httpx.{cel.attr}"
        nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
        if nazwa == "_rclone_uruchom":
            znacznik = znacznik or "rclone"
        for cel_obiekt in parytet._obiekty_wywolania(wezel, importy, obiekt.__globals__):
            if isinstance(cel_obiekt, types.FunctionType) and cel_obiekt.__module__.startswith(
                "eliczydlo"
            ):
                nastepne.append((cel_obiekt.__module__, cel_obiekt.__qualname__))
            elif isinstance(cel_obiekt, type) and cel_obiekt.__module__.startswith("eliczydlo"):
                nastepne.extend(
                    (metoda.__module__, metoda.__qualname__)
                    for metoda in vars(cel_obiekt).values()
                    # Metody NamedTuple mają `__module__` „collections”, więc nie da się ich odszukać ani nie są nasze.
                    if isinstance(metoda, types.FunctionType) and metoda.__module__.startswith("eliczydlo")
                )
    return znacznik, tuple(nastepne)


def _sieciowa(klucz: Klucz) -> str | None:
    widziane = {klucz}
    kolejka_bfs = [klucz]
    while kolejka_bfs:
        biezacy = kolejka_bfs.pop(0)
        znacznik, nastepne = _krok(biezacy)
        if znacznik:
            return f"{biezacy[0]}.{biezacy[1]}: {znacznik}"
        for nastepny in nastepne:
            if nastepny not in widziane:
                widziane.add(nastepny)
                kolejka_bfs.append(nastepny)
    return None


def _dowod_sieci(klucz: Klucz) -> str | None:
    if (dowod := _sieciowa(klucz)) is not None:
        return dowod
    przekazana = _PRZEKAZANE_ZALEZNOSCI.get(klucz)
    if przekazana is None:
        return None
    dowod = _sieciowa(przekazana)
    if dowod is None:
        return None
    return f"{przekazana[0]}.{przekazana[1]} przekazana przez {klucz[1]}: {dowod}"


def _adaptery_sieciowe() -> dict[str, str]:
    return {
        nazwa: dowod
        for nazwa, funkcja in sorted(vars(polecenia).items())
        if isinstance(funkcja, types.FunctionType)
        and funkcja.__module__ == polecenia.__name__
        and not nazwa.startswith("_")
        and (dowod := _dowod_sieci((funkcja.__module__, funkcja.__qualname__))) is not None
    }


def test_detektor_widzi_siec_tam_gdzie_plan_i_nie_widzi_jej_w_operacji_lokalnej():
    sieciowe = _adaptery_sieciowe()
    assert {"wykonaj_ksef_pull", "wyslij_jpk_v7m", "wyslij_kopie_do_celow"} <= set(sieciowe)
    assert "wyslij_fakture_email" in sieciowe
    assert "rozstrzygnij_probe_ksef_recznie" not in sieciowe
    assert "zamknij_miesiac" not in sieciowe


def test_przekazana_zaleznosc_siecie_i_adapter_ja_przekazuje():
    for klucz, (modul, nazwa) in _PRZEKAZANE_ZALEZNOSCI.items():
        assert _sieciowa((modul, nazwa)) is not None, (modul, nazwa)
        nazwy = {
            wezel.id
            for wezel in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(parytet._obiekt(klucz)))))
            if isinstance(wezel, ast.Name)
        }
        assert nazwa in nazwy, (klucz, nazwa)


def test_trzy_listy_rodzajow_sa_rowne():
    assert set(rodzaje.ADAPTERY) == set(kolejka.RODZAJE) == set(kolejka.PARAMETRY)
    assert set(kolejka.RODZAJE_BEZ_DEKODERA) <= set(kolejka.RODZAJE)


def test_kazdy_adapter_sieciowy_ma_rodzaj_w_kolejce():
    bez_rodzaju = {
        nazwa: dowod
        for nazwa, dowod in _adaptery_sieciowe().items()
        if nazwa not in rodzaje.ADAPTERY.values()
        and _ADAPTERY_WOLANE_PRZEZ_ODPOWIEDNIK.get(nazwa) not in rodzaje.ADAPTERY.values()
    }
    assert not bez_rodzaju, (
        "Adaptery łączące się z siecią bez rodzaju w kolejce (strona nie ma "
        "sieci, więc nie ma jak ich wykonać):\n  "
        + "\n  ".join(f"{n}  ({d})" for n, d in bez_rodzaju.items())
    )


def test_kazdy_rodzaj_wskazuje_istniejacy_adapter_sieciowy():
    sieciowe = _adaptery_sieciowe()
    zle = {
        rodzaj: nazwa
        for rodzaj, nazwa in rodzaje.ADAPTERY.items()
        if nazwa not in sieciowe
    }
    assert not zle, (
        "Rodzaje kolejki bez istniejącego adaptera sieciowego w "
        f"klienci/polecenia.py: {zle}"
    )


def test_parametry_rodzaju_to_argumenty_adaptera():
    """Nazwy i opcjonalność z `kolejka.PARAMETRY` zgadzają się z sygnaturą
    adaptera (poza `cfg`, `conn`, `kontekst` i `_ARGUMENTY_POZA_KOLEJKA`)."""
    rozjazdy: dict[str, object] = {}
    for rodzaj, nazwa in sorted(rodzaje.ADAPTERY.items()):
        if rodzaj in kolejka.RODZAJE_BEZ_DEKODERA:
            continue
        funkcja = getattr(polecenia, nazwa, None)
        if funkcja is None:
            continue  # brak adaptera czerwieni test wyżej
        parametry = list(inspect.signature(funkcja).parameters.values())[2:]
        z_sygnatury = {
            p.name: p.default is not inspect.Parameter.empty
            for p in parametry
            if p.name != "kontekst"
            and p.name not in _ARGUMENTY_POZA_KOLEJKA
            and p.name not in _POZA_KOLEJKA_RODZAJU.get(rodzaj, frozenset())
        }
        z_kolejki = {n: typ.endswith("?") for n, typ in kolejka.PARAMETRY[rodzaj].items()}
        if z_sygnatury != z_kolejki:
            rozjazdy[rodzaj] = {"adapter": z_sygnatury, "kolejka": z_kolejki}
    assert not rozjazdy, rozjazdy


def test_odpowiednik_z_napisami_formularza_woła_adapter_okna():
    """`wystaw_fakture_z_formularza` (rodzaj `faktura_wystaw`) składa
    `zbuduj_dane` z napisów i woła TEN SAM `wystaw_fakture` co okno — nie
    ma własnej, drugiej ścieżki wystawiania."""
    for adapter_okna, odpowiednik in _ADAPTERY_WOLANE_PRZEZ_ODPOWIEDNIK.items():
        assert odpowiednik in rodzaje.ADAPTERY.values()
        _znacznik, nastepne = _krok((polecenia.__name__, odpowiednik))
        assert (polecenia.__name__, adapter_okna) in nastepne, (adapter_okna, odpowiednik)
