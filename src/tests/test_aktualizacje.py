"""Testy `uslugi.aktualizacje` — sprawdzanie nowej wersji (GitHub
Releases) i kopia bazy przed aktualizacją.

Sieci tu nie ma: transport httpx jest atrapą (`httpx.MockTransport`),
tym samym wzorcem co w `test_kontrahenci_bialalista.py` i
`test_cli_kontrahenci_rachunek.py`. Jedyny test uderzający w prawdziwe
api.github.com jest oznaczony `siec_test` i domyślnie pominięty
(`addopts` w pyproject.toml), bo mock nie jest dowodem, ale run
automatyczny nie ma prawa zależeć od łącza.

Każdy test ma wskazaną MUTACJĘ kodu produkcyjnego, którą wywraca —
pełna lista przebiegów mutacji leży w
pełna lista przebiegów mutacji leży w raporcie mutacji tego toru
(`mutacje-aktualizacja-programu.md`)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import httpx
import pytest

from eliczydlo import __version__
from eliczydlo.__main__ import main
from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import aktualizacje as uslugi_aktualizacje
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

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


def _transport(
    odpowiedz: httpx.Response | Exception,
    *,
    przechwycone: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if przechwycone is not None:
            przechwycone.append(request)
        if isinstance(odpowiedz, Exception):
            raise odpowiedz
        return odpowiedz

    return httpx.MockTransport(handler)


def _bez_sieci(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    """Podmienia `httpx.Client` tak, że produkcja buduje go z atrapą
    transportu — ten sam wzorzec co w `test_cli_kontrahenci_rachunek.py`:
    CLI nie ma parametru na wstrzyknięcie klienta, więc podmienia się
    fabryka."""
    oryginalny = httpx.Client

    def fabryka(*args: object, **kwargs: object) -> httpx.Client:
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", fabryka)


# --- porównanie wersji -------------------------------------------------------


def test_wyzszy_numer_wydania_znaczy_nowe_wersje():
    assert uslugi_aktualizacje.porownaj_wersje("0.1.0", "v0.2.0") < 0
    assert uslugi_aktualizacje.porownaj_wersje("0.2.0", "v0.1.9") > 0
    assert uslugi_aktualizacje.porownaj_wersje("0.1.0", "v0.1.1") < 0
    assert uslugi_aktualizacje.porownaj_wersje("1.0.0", "v0.9.9") > 0
    # MUTACJA: zamiana kierunku porównania (`<` na `>`) wywraca ten test
    # i test_rownie_wysokie_wydanie_nie_jest_nowa.


def test_rownie_wysokie_wydanie_nie_jest_nowa():
    assert uslugi_aktualizacje.porownaj_wersje("0.1.0", "v0.1.0") == 0
    assert uslugi_aktualizacje.czy_lokalna_ostatnia("0.1.0", "v0.1.0")
    # Krótszy numer porównuje się jak dopełniony zerami: wydanie v0.1 dla
    # programu 0.1.0 to ta sama wersja.
    assert uslugi_aktualizacje.czy_lokalna_ostatnia("0.1.0", "v0.1")
    # MUTACJA: `>` zamiast `>=` w `czy_lokalna_ostatnia` czerwieni tę
    # asercję (równe wydanie byłoby "nowsze").


@pytest.mark.parametrize(
    ("lokalna", "zdalna"),
    [("0.1.0", "v0.pierwsza"), ("0.1.0", "najnowsza"), ("0.1.0", "1"), ("", "v0.2.0")],
)
def test_nieczytelny_numer_wersji_to_odmowa(lokalna: str, zdalna: str):
    with pytest.raises(NieprawidloweDaneError):
        uslugi_aktualizacje.porownaj_wersje(lokalna, zdalna)
    # MUTACJA: poluzowanie `_numer_wersji` (na przykład bez wymagania
    # dwóch członów albo bez `isascii`) czerwieni ten test.


# --- sprawdz_wersje (sieć na atrapie) ----------------------------------------


def test_zapytanie_idzie_do_releases_latest_z_user_agentem(monkeypatch):
    """Jedno zapytanie pod właściwy adres i z nagłówkiem User-Agent:
    GitHub odrzuca żądania bez niego (403), a User-Agent identyfikuje
    program, nie człowieka."""
    przechwycone: list[httpx.Request] = []
    _bez_sieci(
        monkeypatch,
        _transport(httpx.Response(200, json=_wydanie()), przechwycone=przechwycone),
    )

    wynik = uslugi_aktualizacje.sprawdz_wersje(__version__)

    assert len(przechwycone) == 1, "sprawdzenie ma być JEDNYM zapytaniem"
    zadanie = przechwycone[0]
    assert str(zadanie.url) == uslugi_aktualizacje._URL_NAJNOWSZE_WYDANIE
    assert str(zadanie.url).startswith(
        "https://api.github.com/repos/maciejdrazkowski/eliczydlo/"
    )
    assert zadanie.headers.get("user-agent", "").startswith("eliczydlo/")
    # MUTACJA: usunięcie nagłówka User-Agent z `_NAGLOWKI` czerwieni ten
    # test.


def test_wyzsze_wydanie_znaczy_jest_nowa(monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie())))

    wynik = uslugi_aktualizacje.sprawdz_wersje("0.1.0")

    assert wynik.blad is None
    assert wynik.jest_nowa is True
    assert wynik.najnowsza == _TAG_NOWSZA
    assert wynik.nazwa_wydania == f"eLiczydło {_TAG_NOWSZA}"
    assert wynik.adres == _wydanie()["html_url"]
    assert wynik.opublikowana == "2026-12-04T09:09:05Z"
    assert wynik.lokalna == "0.1.0"
    # MUTACJA: porównanie w złej kolejności (`porownaj_wersje(tag,
    # lokalna)`) odwróci wynik — starsze wydanie "nowsze", nowsze "aktualne".


def test_rownie_wysokie_wydanie_znaczy_program_aktualny(monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie("v0.1.0"))))

    wynik = uslugi_aktualizacje.sprawdz_wersje("0.1.0")

    assert wynik.blad is None
    assert wynik.jest_nowa is False
    assert wynik.najnowsza == "v0.1.0"


def test_awaria_http_to_wynik_z_bledem_nie_wyjatek(monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(500, text="boom")))

    wynik = uslugi_aktualizacje.sprawdz_wersje(__version__)

    assert wynik.blad is not None
    assert wynik.jest_nowa is False
    assert wynik.najnowsza is None
    # MUTACJA: rzucony wyjątek zamiast wyniku z polem `blad` wywraca ten
    # test (sprawdzenie ma być odmową opisaną, nie awarią).


def test_awaria_polaczenia_to_wynik_z_bledem(monkeypatch):
    _bez_sieci(
        monkeypatch,
        _transport(httpx.ConnectTimeout("brak łączności", request=httpx.Request("GET", "x"))),
    )

    wynik = uslugi_aktualizacje.sprawdz_wersje(__version__)

    assert wynik.blad is not None
    assert wynik.najnowsza is None
    assert wynik.jest_nowa is False


def test_odpowiedz_bez_tag_name_nie_jest_wiedza(monkeypatch):
    """Program nie zgaduje: odpowiedź bez czytelnego numeru zostaje
    nazwana brakiem wiedzy (`najnowsza=None`, `blad`), nigdy "aktualnie".
    Sprzeczny napis ("nie ma nowej wersji") przy nieczytelnej odpowiedzi
    jest dokładnie tym, czego reguła 3 zabrania."""
    dane = _wydanie()
    del dane["tag_name"]
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=dane)))

    wynik = uslugi_aktualizacje.sprawdz_wersje("0.1.0")

    assert wynik.blad is not None
    assert wynik.najnowsza is None
    assert wynik.jest_nowa is False
    # MUTACJA: `dane.get("tag_name", "")` podmienione na sztywny domyślnik
    # albo pominięcie odmowy czerwieni ten test.


def test_nieczytelny_tag_wydania_nie_jest_wiedza(monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie("wydanie-grudnia"))))

    wynik = uslugi_aktualizacje.sprawdz_wersje("0.1.0")

    assert wynik.blad is not None
    assert wynik.najnowsza is None, (
        "surowy napis z sieci nie może być pokazany jako odczytany numer"
    )
    assert wynik.jest_nowa is False


def test_odpowiedz_nie_obiekt_json_nie_jest_wiedza(monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=["v9.9.9"])))

    wynik = uslugi_aktualizacje.sprawdz_wersje("0.1.0")

    assert wynik.blad is not None
    assert wynik.najnowsza is None


# --- sprawdz_i_odnotuj (dziennik) --------------------------------------------


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
            "aktualizacja": {"sprawdzaj_przy_starcie": False},
        },
    )


@pytest.fixture
def conn(cfg: Konfiguracja):
    sciezka = cfg.sciezka("baza_danych")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return Kontekst.nowy(NIP_TESTOWY, "test", reason="test uslugi.aktualizacje")


def _wpisy(conn: sqlite3.Connection, operacja: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
    ).fetchall()


def test_sprawdzenie_zostawia_wiersz_w_dzienniku(cfg, conn, kontekst, monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie())))

    wynik = uslugi_aktualizacje.sprawdz_i_odnotuj(cfg, conn, kontekst=kontekst)

    assert wynik.jest_nowa is True
    wiersze = _wpisy(conn, "aktualizacja_sprawdz")
    assert len(wiersze) == 1
    assert f'"najnowsza": "{_TAG_NOWSZA}"' in wiersze[0]["dane_po"]
    assert '"jest_nowa": true' in wiersze[0]["dane_po"]
    # MUTACJA: usunięcie `dziennik.zapisz` z `sprawdz_i_odnotuj` czerwieni
    # ten test — bez wiersza sprawdzenie byłoby deklaracją bez dowodu
    # (reguła 3).


def test_nieudane_sprawdzenie_te_zostawia_wiersz(cfg, conn, kontekst, monkeypatch):
    """Historia ma pokazywać, kiedy program NAPRAWDĘ sprawdzał — także
    nieudane próby. Tym samym schemat co historia weryfikacji rachunku na
    białej liście."""
    _bez_sieci(monkeypatch, _transport(httpx.Response(503, text="unavailable")))

    wynik = uslugi_aktualizacje.sprawdz_i_odnotuj(cfg, conn, kontekst=kontekst)

    assert wynik.blad is not None
    wiersze = _wpisy(conn, "aktualizacja_sprawdz")
    assert len(wiersze) == 1
    # `dane_po` w bazie to JSON, więc znak nowej linii z komunikatu błędu
    # jest zapisany jako `\n`; porównuję fragment bez nowych linii.
    assert "503 Service Unavailable" in wiersze[0]["dane_po"]


def test_okno_zdalne_porownuje_wlasna_wersje_nie_wersje_serwera(cfg, conn, kontekst, monkeypatch):
    """Okno w trybie zdalnym zleca sprawdzenie serwerowi, ale porownuje SWOJĄ wersję (0.1.0).
    Wydanie v0.2.0 jest dla okna nowe (0.2.0 > 0.1.0), a dla serwera na procesie 0.2.0 byłoby
    aktualne. Bez argumentu `lokalna` porównanie idzie z wersją procesu: jest_nowa=False."""
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie("v0.2.0"))))

    wynik = uslugi_aktualizacje.sprawdz_i_odnotuj(cfg, conn, kontekst=kontekst, lokalna="0.1.0")

    assert wynik.lokalna == "0.1.0"
    assert wynik.jest_nowa is True
    wiersze = _wpisy(conn, "aktualizacja_sprawdz")
    assert '"lokalna": "0.1.0"' in wiersze[0]["dane_po"]


# --- flaga configu ------------------------------------------------------------


def test_flaga_przy_starcie_domyslnie_wylaczona(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
        },
    )
    assert cfg.aktualizacja_sprawdzaj_przy_starcie is False
    # MUTACJA: odwrócony domyślnik (`True`) czerwieni ten test — program
    # nie ma prawa łączyć się z GitHubem bez polecenia.


def test_flaga_przy_starcie_wlaczona(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            "aktualizacja": {"sprawdzaj_przy_starcie": True},
        },
    )
    assert cfg.aktualizacja_sprawdzaj_przy_starcie is True


def test_flaga_napisem_zamiast_flagi_to_odmowa(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "dane/eliczydlo.db",
            },
            # Napis w cudzysłowie to w TOML napis, nie flaga.
            "aktualizacja": {"sprawdzaj_przy_starcie": "false"},
        },
    )
    with pytest.raises(KonfiguracjaError, match="sprawdzaj_przy_starcie"):
        _ = cfg.aktualizacja_sprawdzaj_przy_starcie
    # MUTACJA: usunięcie sprawdzającego `isinstance` czerwieni ten test
    # (napis "false" przelatywałby jako prawda przy `if cfg...`).


# --- kopia przed aktualizacją -------------------------------------------------


def test_kopia_przed_aktualizacja_zostawia_zrzut_i_wiersz(cfg, conn, kontekst):
    zrzut = uslugi_aktualizacje.kopia_przed_aktualizacja(
        cfg, conn, kontekst=kontekst, wersja_docelowa=_TAG_NOWSZA
    )

    zrzuty = list((cfg.katalog_glowny / "dane" / "backup").glob("*.db"))
    assert [p.name for p in zrzuty] == [zrzut.nazwa_pliku]

    wiersz = _wpisy(conn, "aktualizacja_kopia")
    assert len(wiersz) == 1
    assert zrzut.nazwa_pliku in wiersz[0]["dane_po"]
    assert _TAG_NOWSZA in wiersz[0]["dane_po"]
    # Zrzut dostaje też zwykły ślad kopii (ta sama machina co backup zrzut).
    assert len(_wpisy(conn, "backup_zrzut")) == 1
    # MUTACJA: usunięcie wpisu `aktualizacja_kopia` (albo wpisanie złej
    # wersji docelowej) czerwieni ten test — powiązanie zrzutu z wersją,
    # do której się przenosisz, jest treścią tej funkcji.


def test_kopia_przed_aktualizacja_bez_wersji_to_odmowa(cfg, conn, kontekst):
    with pytest.raises(NieprawidloweDaneError, match="wersji"):
        uslugi_aktualizacje.kopia_przed_aktualizacja(
            cfg, conn, kontekst=kontekst, wersja_docelowa="   "
        )
    # Kopia nie powstaje: odmowa jest PRZED krokiem nieodwracalnym.
    assert not (cfg.katalog_glowny / "dane" / "backup").exists()
    # MUTACJA: `cel = wersja_docelowa.strip()` zamienione na surową wartość
    # sprawia, że spacje przechodzą — test czerwieni.


# --- konsola (main) ------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Katalog roboczy jak w `test_cli_backup_bez_sekcji.py`: config
    kompletny z sekcją `[backup]`, baza w `dane/`."""
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\ncele = []\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_cli_sprawdz_nowa_wersja_konczy_sie_kodem_zero(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie())))

    kod = _uruchom(repo, "aktualizacja", "sprawdz")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "Jest nowa wersja" in wyjscie
    assert _TAG_NOWSZA in wyjscie
    # Komunikat podaje wykonalny następny krok, nie sam fakt.
    assert f"aktualizacja kopia --wersja {_TAG_NOWSZA}" in wyjscie
    # MUTACJA: pomylenie gałęzi wyniku (`jest_nowa` vs `aktualny`) czerwieni
    # ten test i test_rownie_wysokie_wydanie_znaczy_program_aktualny.


def test_cli_sprawdz_aktualna_wersja_konczy_sie_kodem_zero(repo, capsys, monkeypatch):
    _bez_sieci(monkeypatch, _transport(httpx.Response(200, json=_wydanie("v0.1.0"))))

    kod = _uruchom(repo, "aktualizacja", "sprawdz")

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "Program jest aktualny" in wyjscie


def test_cli_sprawdz_awaria_sieci_konczy_sie_kodem_jeden(repo, capsys, monkeypatch):
    """Kod 1 mówi „sprawdzenia nie było" — skrypt owijający polecenie ma
    dostać sygnał, że aktualizacji nie potwierdzono."""
    _bez_sieci(
        monkeypatch,
        _transport(httpx.ConnectTimeout("brak łączności", request=httpx.Request("GET", "x"))),
    )

    kod = _uruchom(repo, "aktualizacja", "sprawdz")

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    # MUTACJA: `return 0` po awarii czerwieni ten test.


def test_cli_kopia_przed_aktualizacja_zostawia_zrzut_i_dziennik(repo, capsys):
    kod = _uruchom(repo, "aktualizacja", "kopia", "--wersja", _TAG_NOWSZA)

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert _TAG_NOWSZA in wyjscie
    zrzuty = list((repo / "dane" / "backup").glob("*.db"))
    assert len(zrzuty) == 1

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = _wpisy(conn, "aktualizacja_kopia")
        assert len(wiersz) == 1
        assert _TAG_NOWSZA in wiersz[0]["dane_po"]
        assert zrzuty[0].name in wiersz[0]["dane_po"]
    finally:
        conn.close()
    # MUTACJA: odmowa w CLI bez `--wersja` (usunięcie `required=True`)
    # wywraca `test_cli_kopia_bez_wersji_odmawia`.


def test_cli_kopia_bez_wersji_odmawia(repo, capsys):
    """`--wersja` jest wymagane na poziomie parsera: bez niego argparse
    kończy się kodem 2 i instrukcją użycia, zanim cokolwiek dotknie bazy."""
    with pytest.raises(SystemExit):
        _uruchom(repo, "aktualizacja", "kopia")
    assert "--wersja" in capsys.readouterr().err


def test_cli_kopia_nie_laczy_sie_z_siecia(repo, monkeypatch):
    """Kopia przed aktualizacją jest krokiem LOKALNYM: nie woła httpx w
    ogóle. Bez tego pilnowania wystarczyłoby przecieknięte wołanie
    sprawdzenia w środku kopii, żeby `aktualizacja kopia` otworzyło
    połączenie, którego właściciel nie zlecał."""
    def _zakazany_klient(*args: object, **kwargs: object) -> None:
        raise AssertionError("kopia przed aktualizacją nie ma prawa otwierać sieci")

    monkeypatch.setattr(httpx, "Client", _zakazany_klient)

    assert _uruchom(repo, "aktualizacja", "kopia", "--wersja", _TAG_NOWSZA) == 0
    # MUTACJA: wołanie `sprawdz_wersje` dodane w `kopia_przed_aktualizacja`
    # czerwieni ten test.

# --- prawdziwa sieć (ręcznie: pytest -m siec_test) ----------------------------


@pytest.mark.siec_test
def test_realne_sprawdzenie_github_releases():
    """Prawdziwe jedno zapytanie do api.github.com: repo ma co najmniej
    jedno wydanie albo odpowiedź jasno mówi o braku (404) — oba stany są
    wynikiem z polem, nie wyjątkiem. Bieg ręczny: mock nie jest dowodem."""
    wynik = uslugi_aktualizacje.sprawdz_wersje(__version__)
    if wynik.blad is not None and "404" in wynik.blad:
        pytest.skip("repozytorium nie ma jeszcze żadnego wydania (404)")
    assert wynik.blad is None, f"Zapytanie do api.github.com nie powiodło się: {wynik.blad}"
    assert wynik.najnowsza is not None
    assert wynik.najnowsza.startswith("v")
