"""Testy czujki przepisów (`scripts/sprawdz_przepisy.py`) i wspólnej części czujek (`scripts/_czujka.py`).

Odpowiedzi źródeł (ELI Sejmu, RSS, wydania KSeF) to zapisane próbki z `dane/czujka_przepisy/`.
Dane przepisów, brzmienia i zestawienie starych kluczy są tymczasowe i fikcyjne: każdy test
dopisuje własne wpisy do katalogu z `tmp_path`, więc wynik nie zależy od bieżących danych programu.
Każdy test podstawia własny pobieracz (słownik adres -> bajty) albo czyta tekst z pliku, więc
nic nie wychodzi do sieci. Oczekiwane wartości są przepisane z opisu albo policzone ręcznie,
nie funkcjami czujki.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
#: `scripts/` nie jest pakietem; skrypt importuje `_czujka` i `_jednostki` po ścieżce, więc test
#: kładzie ten katalog na `sys.path` i ładuje moduły z tej samej kopii.
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import _czujka  # noqa: E402


def _zaladuj(nazwa: str) -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    # Dataclass z `from __future__ import annotations` szuka modułu w `sys.modules`.
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


sprawdz_przepisy = _zaladuj("sprawdz_przepisy")
# Kontrola certyfikatu MF z programu, zanim fixtura zasiewu ją wyłączy; pełny bieg ją przywraca.
SPRAWDZ_CERTYFIKAT_MF = sprawdz_przepisy.sprawdz_certyfikat_mf

KATALOG_DANYCH = Path(__file__).resolve().parent / "dane" / "czujka_przepisy"
#: Okno delty w testach: `since` otwiera okno, w którym próbki mają swoje wpisy.
OD = "2026-11-28T00:00:00"
#: Data pozycji fikcyjnego kanału RSS: wewnątrz okna.
DATA_W_OKNIE = "Mon, 30 Nov 2026 14:52:00 +0100"
ELI_PIT = "DU/1991/350"
ELI_TJ_PIT = "DU/2026/592"


def _zloty(nazwa: str) -> bytes:
    return (KATALOG_DANYCH / nazwa).read_bytes()


class FikcyjneZrodla:
    """Pobieracz z gotowymi odpowiedziami; adres bez odpowiedzi to błąd sieci."""

    def __init__(self) -> None:
        self.odpowiedzi: dict[str, bytes] = {}
        self.odebrane: list[str] = []
        self.naglowki: list[dict[str, str] | None] = []

    def dodaj(self, adres: str, zawartosc: bytes | str) -> None:
        self.odpowiedzi[adres] = zawartosc if isinstance(zawartosc, bytes) else zawartosc.encode()

    def bez(self, adres: str) -> None:
        """Usuwa odpowiedź, więc adres znów jest błędem sieci."""
        self.odpowiedzi.pop(adres, None)

    def __call__(self, adres: str, naglowki: dict[str, str] | None = None) -> bytes:
        self.odebrane.append(adres)
        self.naglowki.append(naglowki)
        if adres not in self.odpowiedzi:
            raise _czujka.BladZrodla(f"nie udało się pobrać {adres}: brak odpowiedzi")
        return self.odpowiedzi[adres]


class FikcyjnyGh:
    """Wywołania `gh`: listowanie zwraca otwarte tytuły, tworzenie zapisuje wywołanie.

    Zgłoszenie z etykietą z `odrzucona_etykieta` się nie udaje, jak przy etykiecie, której repozytorium nie zna.
    """

    def __init__(self, otwarte: list[str] | None = None, odrzucona_etykieta: str | None = None) -> None:
        self.otwarte = otwarte or []
        self.odrzucona_etykieta = odrzucona_etykieta
        self.wywolania: list[tuple[str, ...]] = []

    def __call__(self, *argumenty: str) -> subprocess.CompletedProcess[str]:
        self.wywolania.append(argumenty)
        if argumenty[1] == "list":
            pozycje = [{"number": i + 1, "title": tytul} for i, tytul in enumerate(self.otwarte)]
            return subprocess.CompletedProcess(argumenty, 0, json.dumps(pozycje), "")
        if self.odrzucona_etykieta is not None and self.odrzucona_etykieta in argumenty:
            return subprocess.CompletedProcess(argumenty, 1, "", "gh: nie ma takiej etykiety")
        return subprocess.CompletedProcess(argumenty, 0, "", "")


@pytest.fixture(autouse=True)
def pamiec_odnosnikow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pusty plik odnośników w katalogu testu, żeby test nie czytał ani nie zmieniał pliku z repozytorium."""
    plik = tmp_path / "przepisy_odnosniki.json"
    sprawdz_przepisy.zapisz_odnosniki({}, plik)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    return plik


@pytest.fixture
def katalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Katalog pakietu z pustymi danymi i bez zestawienia starych kluczy; testy dopisują własne pliki."""
    kat = tmp_path / "eliczydlo"
    (kat / "przepisy" / "dane").mkdir(parents=True)
    (kat / "przepisy" / "jednostki").mkdir(parents=True)
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_ELICZYDLO", kat)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_STARYCH_KLUCZY", tmp_path / "brak.tsv")
    return kat


def _dane_faktu(klucz: str, jednostka: str, wersje: str) -> str:
    """Plik danych z jednym faktem i podanymi wersjami; `wersje` to bloki `[[fakt.wersja]]`."""
    return (
        f'[[fakt]]\nklucz = "{klucz}"\nnazwa = "Fikcyjna stawka"\njednostka = "ULAMEK"\n'
        'czytaj_na = "dzien_zdarzenia"\nodnawiane = "nie"\n\n'
        f"{wersje}"
        f'\n[[fakt.wersja]]\nod = 1991-01-01\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "{jednostka}" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "{jednostka}" }}]\n'
        'wartosc = "0.19"\n'
    )


def _wersja_z_koncem(do: str, koniec: str, zalezy: str = "") -> str:
    return (
        f'\n[[fakt.wersja]]\nod = 2026-01-01\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}]\n'
        f'wartosc = "0.19"\ndo = {do}\nkoniec = "{koniec}"\n{zalezy}'
    )


def _wersja_bez_konca(zalezy: str) -> str:
    """Wersja bez `do`, od 2024-01-01, z `koniec_zalezy_od` jak fakt vat.stawka_podstawowa w danych."""
    return (
        f'\n[[fakt.wersja]]\nod = 2024-01-01\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}]\n'
        f'wartosc = "0.23"\n{zalezy}'
    )


def _zapisz_dane(kat: Path, nazwa: str, tekst: str) -> None:
    (kat / "przepisy" / "dane" / nazwa).write_text(tekst, encoding="utf-8")


# --- Akty i pamięć odnośników ---


def test_akty_z_pliku_daja_skrot_kazdego_aktu(tmp_path: Path) -> None:
    plik = tmp_path / "akty.toml"
    plik.write_text(
        'stan_prawny = 2026-12-15\n\n[[akt]]\neli = "DU/1991/350"\ntytul = "Ustawa o PIT"\nskrot = "ustawa o PIT"\n'
        "sprawdzono = 2026-12-15\n",
        encoding="utf-8",
    )
    assert sprawdz_przepisy.wczytaj_akty(plik) == {ELI_PIT: "ustawa o PIT"}


def test_zapisz_odnosniki_nowy_nieprzyjety_nie_rusza_pliku(pamiec_odnosnikow: Path) -> None:
    """Odnośnik DU/2026/1800, którego nie podano w poleceniu, nie trafia do pamięci: plik zostaje bez zmian."""
    sprawdz_przepisy.zapisz_odnosniki({ELI_PIT: sprawdz_przepisy.StanAktu(None, None, frozenset())}, pamiec_odnosnikow)
    przed = pamiec_odnosnikow.read_text(encoding="utf-8")
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(ELI_PIT),
        json.dumps({"announcementDate": "1991-07-26", "references": {"Akty zmieniające": [{"id": "DU/2026/1800"}]}}),
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.zapisz_odnosniki_aktow(raport, zrodla, akty={ELI_PIT: "ustawa o PIT"})
    assert pamiec_odnosnikow.read_text(encoding="utf-8") == przed
    assert any("nie zapisano odnośników" in ostrzezenie and "DU/2026/1800" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


# --- Nowelizacja z listy aktów ---


def test_nowelizacja_ustawy_o_pit_wymienia_klucz_z_podstawy(katalog: Path) -> None:
    """Zmiana ustawy o PIT wymienia klucz danych, który ma podstawę w tym akcie, z miejscem w akcie."""
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", ""))
    pozycja = {
        "ELI": "DU/2026/1800",
        "displayAddress": "Dz.U. 2026 poz. 1800",
        "title": "Ustawa o zmianie ustawy o podatku dochodowym",
        "status": "obowiązujący",
        "entryIntoForce": "2027-03-01",
        "references": {"Akty zmienione": [{"id": ELI_PIT, "date": "2027-03-01"}]},
    }
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps({"items": [pozycja], "totalCount": 1}))

    def czytaj(eli: str) -> str:
        raise AssertionError("nowelizacja nie ma tekstu jednolitego do porównania")

    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport,
        zrodla,
        od=OD,
        akty={ELI_PIT: "ustawa o PIT"},
        czytaj=czytaj,
        zapamietane={ELI_PIT: sprawdz_przepisy.StanAktu(None, None, frozenset())},
        brzmienia={},
    )
    assert len(raport.zmiany) == 1
    zgloszenie = raport.zmiany[0]
    assert zgloszenie.tytul.startswith("Przepisy: ustawa o PIT, zmiana Dz.U. 2026 poz. 1800")
    assert "`pit.testowa_stawka` (art. 30c ust. 1)" in zgloszenie.tresc


def test_zmiana_jednostki_uzytej_tylko_w_regule_wymienia_regule(katalog: Path) -> None:
    (katalog / "moduly" / "pit").mkdir(parents=True)
    (katalog / "moduly" / "pit" / "reguly.py").write_text(
        f'STAWKA_TESTOWA = Podstawa(eli="{ELI_PIT}", jednostka="art. 30c ust. 1")\n', encoding="utf-8"
    )
    opis = sprawdz_przepisy.klucze_aktu(ELI_PIT)
    assert "reguły:" in opis
    assert "`moduly/pit/reguly.py:STAWKA_TESTOWA` (art. 30c ust. 1)" in opis


def test_stary_klucz_z_zestawienia_dopisany_do_zgloszenia(katalog: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", ""))
    zestawienie = tmp_path / "stare_klucze.tsv"
    zestawienie.write_text("pit_stary_klucz\tpit.testowa_stawka\tjuz_w_dane\tuwaga\n", encoding="utf-8")
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_STARYCH_KLUCZY", zestawienie)
    assert "stary klucz `pit_stary_klucz`" in sprawdz_przepisy.klucze_aktu(ELI_PIT)


def test_brak_zestawienia_nie_psuje_opisu_klucza(katalog: Path) -> None:
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", ""))
    opis = sprawdz_przepisy.klucze_aktu(ELI_PIT)
    assert "`pit.testowa_stawka` (art. 30c ust. 1)" in opis
    assert "stary klucz" not in opis


# --- Brzmienie jednostki: zmiana słowa wobec numeru przypisu ---


def _zapisz_brzmienie(kat: Path, eli_pliku: str, jednostka: str, tresc: str, eli_tekstu: str) -> None:
    """Plik brzmienia w formacie `akty_eli.py brzmienia`; suma sha256 z treści w UTF-8 liczona tutaj niezależnie."""
    suma = hashlib.sha256(tresc.encode("utf-8")).hexdigest()
    (kat / "przepisy" / "jednostki" / f"{eli_pliku}.toml").write_text(
        f'[[jednostka]]\njednostka = "{jednostka}"\n\n[[jednostka.wersja]]\nod = 2026-04-01\n'
        f'eli_tekstu = "{eli_tekstu}"\nstan_prawny = 2026-04-01\nsha256 = "{suma}"\ntresc = "{tresc}"\n',
        encoding="utf-8",
    )


def _pozycja_tj() -> dict:
    return {
        "ELI": ELI_TJ_PIT,
        "displayAddress": "Dz.U. 2026 poz. 592",
        "status": "obowiązujący",
        "references": {"Tekst jednolity dla aktu": [{"id": ELI_PIT, "date": "2026-04-01"}]},
    }


def _porownaj_tj(katalog: Path, tekst_nowy: str) -> tuple[list[str], _czujka.Raport]:
    """Wiersze o jednostce tekstu jednolitego wobec zapisanego brzmienia i raport z wpisami ogólnymi."""
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "pkt 1", ""))
    raport = _czujka.Raport()
    wiersze = sprawdz_przepisy.jednostki_zmiany(
        _pozycja_tj(),
        [(ELI_PIT, sprawdz_przepisy.TEKST_JEDNOLITY, "2026-04-01")],
        {ELI_PIT: "ustawa o PIT"},
        lambda eli: tekst_nowy,
        raport,
        sprawdz_przepisy.wczytaj_brzmienia(katalog, DZIEN_BIEGU),
        DZIEN_BIEGU,
    )
    return wiersze, raport


def test_numer_przypisu_nie_daje_zgloszenia(katalog: Path) -> None:
    """`1)` doklejony do wyrazu to przypis, nie zmiana treści: brzmienie bez zmiany, zero wierszy."""
    _zapisz_brzmienie(katalog, "DU-1991-350", "pkt 1", "Podatek wynosi 19 procent dochodu.", ELI_TJ_PIT)
    wiersze, raport = _porownaj_tj(katalog, "Podatek wynosi 19 procent dochodu.1)")
    assert wiersze == []
    assert raport.ostrzezenia == []
    assert any("brzmienie bez zmiany" in wpis for wpis in raport.sprawdzone)


def test_zmiana_slowa_w_ustepie_daje_zgloszenie_z_obu_brzmien(katalog: Path) -> None:
    _zapisz_brzmienie(katalog, "DU-1991-350", "pkt 1", "Podatek wynosi 19 procent dochodu.", ELI_TJ_PIT)
    wiersze, _raport = _porownaj_tj(katalog, "Podatek wynosi 20 procent dochodu.1)")
    assert len(wiersze) == 1
    assert "ZMIANA BRZMIENIA względem DU/2026/592" in wiersze[0]
    assert "zapisane: Podatek wynosi 19 procent dochodu." in wiersze[0]
    assert "nowe: Podatek wynosi 20 procent dochodu." in wiersze[0]


def _zapisz_wersje_brzmienia(kat: Path, wersje: list[tuple[str, str | None, str, str]]) -> None:
    """Plik brzmień `pkt 1` z wersjami `(od, do, eli_tekstu, tresc)`; suma sha256 z treści liczona tutaj niezależnie."""
    bloki = []
    for od, do, eli_tekstu, tresc in wersje:
        suma = hashlib.sha256(tresc.encode("utf-8")).hexdigest()
        koniec = f"do = {do}\n" if do else ""
        bloki.append(
            f'[[jednostka.wersja]]\nod = {od}\n{koniec}eli_tekstu = "{eli_tekstu}"\nstan_prawny = {od}\n'
            f'sha256 = "{suma}"\ntresc = "{tresc}"\n'
        )
    (kat / "przepisy" / "jednostki" / "DU-1991-350.toml").write_text(
        '[[jednostka]]\njednostka = "pkt 1"\n\n' + "\n".join(bloki), encoding="utf-8"
    )


@pytest.mark.parametrize("znak", ["<", "[", "„", "(", ",", "-"])
def test_numer_po_znaku_zmiany_nie_jest_przypisem(znak: str) -> None:
    """Numer punktu po `<`, `[`, `„`, `(`, przecinku albo myślniku zostaje: to znacznik zmiany albo wyliczenie."""
    assert sprawdz_przepisy._do_porownania(f"{znak}3) treść") == f"{znak}3) treść"


@pytest.mark.parametrize(("tekst", "oczekiwano"), [("podatku29) treść", "podatku treść"), ("1.29) treść", "1. treść")])
def test_przypis_po_litere_lub_kropce_nadal_znika(tekst: str, oczekiwano: str) -> None:
    assert sprawdz_przepisy._do_porownania(tekst) == oczekiwano


def test_zmiana_numeru_punktu_w_cudzyslowie_daje_zgloszenie(katalog: Path) -> None:
    """`„1)` zapisane i `„2)` w nowym tekście to zmiana brzmienia, a nie to samo z przypisem wyciętym."""
    _zapisz_brzmienie(katalog, "DU-1991-350", "pkt 1", "Stawka „1) 17 %.", ELI_TJ_PIT)
    wiersze, _raport = _porownaj_tj(katalog, "Stawka „2) 17 %.")
    assert len(wiersze) == 1
    assert "ZMIANA BRZMIENIA względem DU/2026/592" in wiersze[0]


@pytest.mark.parametrize(
    "wersje",
    [
        [("2027-01-01", None, ELI_TJ_PIT, "Podatek wynosi 19 procent dochodu.")],
        [("2024-01-01", "2025-12-31", ELI_TJ_PIT, "Podatek wynosi 19 procent dochodu.")],
    ],
    ids=["wersja-przyszla", "wersja-wygasla"],
)
def test_brzmienie_spoza_dnia_biegu_idzie_do_recznego_sprawdzenia(katalog: Path, wersje: list) -> None:
    """Wersja przyszła albo wygaśaną nie jest tekstem do porównania: jednostka idzie do ręcznego sprawdzenia."""
    _zapisz_wersje_brzmienia(katalog, wersje)
    wiersze, raport = _porownaj_tj(katalog, "Podatek wynosi 20 procent dochodu.")
    assert len(wiersze) == 1
    assert "brak zapisanego brzmienia" in wiersze[0]
    assert "ZMIANA BRZMIENIA" not in wiersze[0]
    assert raport.ostrzezenia == []


def test_wczytaj_brzmienia_bierze_najnowsza_wersje(katalog: Path) -> None:
    _zapisz_wersje_brzmienia(
        katalog, [("2024-01-01", None, "DU/2024/1", "stara"), ("2026-04-01", None, "DU/2026/592", "nowa")]
    )
    brzmienia = sprawdz_przepisy.wczytaj_brzmienia(katalog, date(2026, 6, 15))
    assert brzmienia[ELI_PIT]["pkt 1"] == sprawdz_przepisy.ZapisaneBrzmienie(
        "DU/2026/592", "nowa", sprawdz_przepisy.sha256_tekstu("nowa")
    )


@pytest.mark.parametrize(("dzien", "oczekiwano"), [(date(2025, 12, 31), "stara"), (date(2026, 1, 1), "nowa")])
def test_wczytaj_brzmienia_koniec_okna_wlacznie(katalog: Path, dzien: date, oczekiwano: str) -> None:
    """`do` wchodzi do okna, a `od` nowej wersji zaczyna już nową wersję: granica dnia jest po obu stronach."""
    _zapisz_wersje_brzmienia(
        katalog, [("2024-01-01", "2025-12-31", "DU/2024/1", "stara"), ("2026-01-01", None, "DU/2026/1", "nowa")]
    )
    assert sprawdz_przepisy.wczytaj_brzmienia(katalog, dzien)[ELI_PIT]["pkt 1"].tresc == oczekiwano


def test_wczytaj_brzmienia_przyszla_i_wygasla_nie_sa_brzmieniem(katalog: Path) -> None:
    """Bez wersji obowiązującej w dniu biegu jednostki nie ma w wyniku; najstarsza ani najnowsza nie zastępuje jej."""
    _zapisz_wersje_brzmienia(katalog, [("2027-01-01", None, "DU/2027/1", "przyszła")])
    assert "pkt 1" not in sprawdz_przepisy.wczytaj_brzmienia(katalog, date(2026, 6, 15))[ELI_PIT]
    _zapisz_wersje_brzmienia(katalog, [("2024-01-01", "2025-12-31", "DU/2024/1", "wygasła")])
    assert "pkt 1" not in sprawdz_przepisy.wczytaj_brzmienia(katalog, date(2026, 6, 15))[ELI_PIT]


def test_wczytaj_brzmienia_zla_suma_to_blad(katalog: Path) -> None:
    """Zapisany tekst musi mieć sumę z tej treści, jak w programie: rozjazd to błąd danych, nie cicha zmiana."""
    (katalog / "przepisy" / "jednostki" / "DU-1991-350.toml").write_text(
        '[[jednostka]]\njednostka = "pkt 1"\n\n[[jednostka.wersja]]\nod = 2026-04-01\neli_tekstu = "DU/2026/592"\n'
        'stan_prawny = 2026-04-01\nsha256 = "00"\ntresc = "nowa"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="sha256"):
        sprawdz_przepisy.wczytaj_brzmienia(katalog, date(2026, 6, 15))


# --- Wiersze bez porównania ---


def test_tysiac_jednostek_bez_porownania_to_jeden_wiersz() -> None:
    jednostki = [f"art. {numer}" for numer in range(1000)]
    wiersz = sprawdz_przepisy._wiersz_bez_porownania("ustawa o PIT", "nowelizacja bez tekstu do porównania", jednostki)
    assert "\n" not in wiersz
    assert wiersz.startswith("- 1000 jednostek w ustawa o PIT: do ręcznego sprawdzenia, nowelizacja bez tekstu do porównania. Jednostki: art. 0, ")
    assert wiersz.endswith("art. 19, i jeszcze 980")


# --- Dane przepisów: koniec wartości ---


def test_nastepna_wartosc_w_60_dniach_bez_nastepczyni_daje_zgloszenie(katalog: Path) -> None:
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", _wersja_z_koncem("2026-12-31", "nastepna_wartosc")))
    zgloszenia = sprawdz_przepisy.zgloszenia_danych(date(2026, 12, 1), katalog)
    assert [z.tytul for z in zgloszenia] == ["Przepisy: pit.testowa_stawka kończy się 2026-12-31, brak następnej wartości"]


def test_nastepna_wartosc_poza_60_dniami_nie_daje_zgloszenia(katalog: Path) -> None:
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", _wersja_z_koncem("2026-12-31", "nastepna_wartosc")))
    assert sprawdz_przepisy.zgloszenia_danych(date(2026, 9, 1), katalog) == []


def test_nastepna_wartosc_z_nastepczynia_nie_daje_zgloszenia(katalog: Path) -> None:
    wersje = _wersja_z_koncem("2026-12-31", "nastepna_wartosc") + (
        '\n[[fakt.wersja]]\nod = 2027-01-01\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}]\nwartosc = "0.20"\n'
    )
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", wersje))
    assert sprawdz_przepisy.zgloszenia_danych(date(2026, 12, 1), katalog) == []


def test_nastepna_wartosc_po_dniu_do_bez_nastepczyni_daje_zgloszenie(katalog: Path) -> None:
    """Dzień po `do` bez następczyni to brak wartości, a nie spokój: zgłoszenie trwa, aż pojawi się wersja."""
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", _wersja_z_koncem("2026-12-31", "nastepna_wartosc")))
    zgloszenia = sprawdz_przepisy.zgloszenia_danych(date(2027, 1, 1), katalog)
    assert [z.tytul for z in zgloszenia] == ["Przepisy: pit.testowa_stawka kończy się 2026-12-31, brak następnej wartości"]


def test_nastepna_wartosc_po_luce_w_datach_daje_zgloszenie(katalog: Path) -> None:
    """Następczyni od 5.01 zostawia lukę po `do` 31.12: ten sam tytuł co bez następczyni, bo wersja nie zaczyna się dzień po końcu."""
    wersje = _wersja_z_koncem("2026-12-31", "nastepna_wartosc") + (
        '\n[[fakt.wersja]]\nod = 2027-01-05\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}]\nwartosc = "0.20"\n'
    )
    _zapisz_dane(katalog, "pit.toml", _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", wersje))
    zgloszenia = sprawdz_przepisy.zgloszenia_danych(date(2026, 12, 1), katalog)
    assert [z.tytul for z in zgloszenia] == ["Przepisy: pit.testowa_stawka kończy się 2026-12-31, brak następnej wartości"]


@pytest.mark.parametrize(("klucz", "dzisiaj", "oczekiwano"), [
    ("vat.stawka_testowa", date(2027, 10, 31), 0),
    ("vat.stawka_testowa", date(2027, 11, 1), 1),
    ("pit.testowa_stawka", date(2027, 11, 1), 1),
])
def test_koniec_zalezy_od_z_do_daje_zgloszenie_od_1_listopada(katalog: Path, klucz: str, dzisiaj: date, oczekiwano: int) -> None:
    """Wersja z `do` 31.12.2027 i osobnym aktem o końcu: zgłoszenie od 1.11.2027 z datą `do` w tytule."""
    zalezy = 'koniec_zalezy_od = { opis = "obwieszczenie z art. 146ef ust. 2, do 31 października", fraza = "końca okresu obowiązywania stawek podatku" }\n'
    _zapisz_dane(katalog, "vat.toml", _dane_faktu(klucz, "art. 30c ust. 1", _wersja_z_koncem("2027-12-31", "uchylony", zalezy)))
    zgloszenia = sprawdz_przepisy.zgloszenia_danych(dzisiaj, katalog)
    assert len(zgloszenia) == oczekiwano
    if oczekiwano:
        assert zgloszenia[0].tytul == f"Przepisy: koniec {klucz} (2027-12-31) nieogłoszony, minął 31 października"


@pytest.mark.parametrize(("dzisiaj", "oczekiwano"), [
    (date(2027, 10, 31), 0),
    (date(2027, 11, 1), 1),
])
def test_koniec_zalezy_od_bez_do_na_prawdziwych_danych(dzisiaj: date, oczekiwano: int) -> None:
    """vat.stawka_podstawowa w danych nie ma `do`: zgłoszenie od 1.11.2027 z rokiem w tytule, bez testowych danych."""
    tytul = "Przepisy: koniec vat.stawka_podstawowa (rok 2027) nieogłoszony, minął 31 października"
    zgloszenia = [z for z in sprawdz_przepisy.zgloszenia_danych(dzisiaj) if z.tytul == tytul]
    assert len(zgloszenia) == oczekiwano


def test_koniec_zalezy_od_bez_do_ma_rok_w_tytule(katalog: Path) -> None:
    zalezy = 'koniec_zalezy_od = { opis = "obwieszczenie z art. 146ef ust. 2, do 31 października", fraza = "końca okresu obowiązywania stawek podatku" }\n'
    _zapisz_dane(katalog, "vat.toml", _dane_faktu("vat.stawka_testowa", "art. 30c ust. 1", _wersja_bez_konca(zalezy)))
    tytuly = [z.tytul for z in sprawdz_przepisy.zgloszenia_danych(date(2028, 11, 1), katalog)]
    assert tytuly == ["Przepisy: koniec vat.stawka_testowa (rok 2028) nieogłoszony, minął 31 października"]


def test_koniec_zalezy_od_bez_do_z_nastepczynia_nie_daje_zgloszenia(katalog: Path) -> None:
    zalezy = 'koniec_zalezy_od = { opis = "obwieszczenie z art. 146ef ust. 2, do 31 października", fraza = "końca okresu obowiązywania stawek podatku" }\n'
    wersje = _wersja_bez_konca(zalezy) + (
        '\n[[fakt.wersja]]\nod = 2027-01-01\nod_rodzaj = "przepis"\n'
        f'od_podstawa = {{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}\n'
        f'podstawy = [{{ eli = "{ELI_PIT}", jednostka = "art. 30c ust. 1" }}]\nwartosc = "0.20"\n'
    )
    _zapisz_dane(katalog, "vat.toml", _dane_faktu("vat.stawka_testowa", "art. 30c ust. 1", wersje))
    assert sprawdz_przepisy.zgloszenia_danych(date(2028, 11, 1), katalog) == []


def test_koniec_zalezy_od_bez_do_zgloszenie_zeszlego_roku_nie_blokuje(katalog: Path) -> None:
    """Otwarte zgłoszenie z zeszłego roku nie blokuje zgłoszenia na nowy rok: tytuł niesie rok, a duplikat jest po tytule."""
    zalezy = 'koniec_zalezy_od = { opis = "obwieszczenie z art. 146ef ust. 2, do 31 października", fraza = "końca okresu obowiązywania stawek podatku" }\n'
    _zapisz_dane(katalog, "vat.toml", _dane_faktu("vat.stawka_testowa", "art. 30c ust. 1", _wersja_bez_konca(zalezy)))
    zeszly = sprawdz_przepisy.zgloszenia_danych(date(2027, 11, 1), katalog)
    biezacy = sprawdz_przepisy.zgloszenia_danych(date(2028, 11, 1), katalog)
    assert [z.tytul for z in zeszly] != [z.tytul for z in biezacy]
    gh = FikcyjnyGh(otwarte=[z.tytul for z in zeszly])
    utworzone = _czujka.zglos(_czujka.Raport(zmiany=biezacy), wykonaj=gh, etykieta="przepisy")
    assert utworzone == [z.tytul for z in biezacy]


def test_frazy_z_danych_biorą_fraze_koniec_zalezy_od(katalog: Path) -> None:
    zalezy = 'koniec_zalezy_od = { opis = "obwieszczenie", fraza = "końca okresu obowiązywania stawek podatku" }\n'
    _zapisz_dane(katalog, "vat.toml", _dane_faktu("vat.stawka_testowa", "art. 30c ust. 1", _wersja_z_koncem("2027-12-31", "uchylony", zalezy)))
    frazy = sprawdz_przepisy.frazy_z_danych(katalog)
    assert [f.fraza for f in frazy] == ["końca okresu obowiązywania stawek podatku"]


# --- Wycinanie i sumy: skróty zgłoszeń ---


def test_skroc_tresc_ciecie_na_koncu_wiersza_i_dopisek() -> None:
    tresc = "a" * 30000 + "\n" + "b" * 30000 + "\n" + "c" * 30000
    wynik = _czujka.skroc_tresc(tresc)
    assert len(wynik) <= 60000
    assert wynik.startswith("a" * 30000 + "\n\nTreść skrócona, pominięto 2 wierszy.")
    assert wynik.endswith("Pełna jest w logu biegu.")


def test_skroc_tresc_krotka_zostaje_bez_zmian() -> None:
    assert _czujka.skroc_tresc("krótka treść") == "krótka treść"


def test_zgloszenie_z_dluga_trescia_mieści_sie_w_limicie(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FikcyjnyGh()
    raport = _czujka.Raport(zmiany=[_czujka.Zmiana(zrodlo="x", tytul="Przepisy: długie", tresc="x" * 70000)])
    _czujka.zglos(raport, wykonaj=gh, etykieta="przepisy")
    zapis = next(wywolanie for wywolanie in gh.wywolania if wywolanie[1] == "create")
    tresc = zapis[zapis.index("--body") + 1]
    assert len(tresc) <= 60000
    assert tresc.endswith("Pełna jest w logu biegu.")
    # Dopisek obiecuje pełną treść w logu, więc log ma ją całą. Wcześniej test sprawdzał tylko dopisek.
    assert "x" * 70000 + "\n" in capsys.readouterr().out


def test_nieudana_etykieta_nadal_tworzy_zgloszenie_z_glowna() -> None:
    gh = FikcyjnyGh(odrzucona_etykieta="nowa-mozliwosc")
    raport = _czujka.Raport(
        zmiany=[_czujka.Zmiana(zrodlo="x", tytul="Przepisy: test", tresc="treść", etykiety=("nowa-mozliwosc",))]
    )
    utworzone = _czujka.zglos(raport, wykonaj=gh, etykieta="przepisy")
    assert utworzone == ["Przepisy: test"]
    assert any("zgłoszenie bez etykiety nowa-mozliwosc" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert any("z etykietą odmówiono: gh: nie ma takiej etykiety" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    ostatnie = [wywolanie for wywolanie in gh.wywolania if wywolanie[1] == "create"][-1]
    assert ostatnie == ("issue", "create", "--label", "przepisy", "--title", "Przepisy: test", "--body", "treść")


# --- Źródła: pokrycie i ostrzeżenia ---


def test_zrodlo_bez_odpowiedzi_daje_ostrzezenie(katalog: Path) -> None:
    raport = sprawdz_przepisy.sprawdz(FikcyjneZrodla(), od=OD, dzisiaj=date(2026, 12, 1))
    assert raport.ostrzezenia
    assert not any(zmiana.zrodlo == "ELI Sejmu: zmiany aktów" for zmiana in raport.zmiany)


def test_pozycja_rss_w_oknie_daje_zgloszenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.ADRES_RSS_GUS,
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Fikcyjny</title>'
        f"<item><title>Przeciętnego miesięcznego wynagrodzenia w sektorze przedsiębiorstw za IV kwartał</title><pubDate>{DATA_W_OKNIE}</pubDate></item>"
        "</channel></rss>",
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(
        raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS", frazy=sprawdz_przepisy.SLOWA_GUS, od=OD
    )
    assert len(raport.zmiany) == 1


def test_wydanie_ksef_w_oknie_daje_zgloszenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    assert len(raport.zmiany) == 1
    assert raport.zmiany[0].tytul.startswith("Przepisy KSeF: nowe wydanie API")


# --- Przywrócone z 9adab2a54: RSS, wydania KSeF i pamięć odnośników ---


def _zloty_json(nazwa: str) -> dict:
    return json.loads(_zloty(nazwa))


def kanal_rss(*tytuly: str) -> bytes:
    pozycje = "".join(
        f"<item><title>{tytul}</title><pubDate>{DATA_W_OKNIE}</pubDate></item>" for tytul in tytuly
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Fikcyjny</title>{pozycje}</channel></rss>'.encode()


@pytest.fixture
def bez_tokenu(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield


def _metadane_pit_z_odnosnikami(zmieniajace: list[str]) -> str:
    return json.dumps(
        {
            "announcementDate": "1991-07-26",
            "entryIntoForce": "1992-01-01",
            "references": {"Akty zmieniające": [{"id": eli} for eli in zmieniajace]},
        }
    )


def test_gus_frazy_na_probce_wszystkie_sprzed_okna() -> None:
    """Cztery prawdziwe komunikaty o przeciętnym wynagrodzeniu wiszą w kanale sprzed okna.

    Kanały trzymają wpisy tygodniami: bez okna daty te same komunikaty
    wracałyby zgłoszeniem w każdym biegu.
    """
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, _zloty("gus-komunikaty-rss.xml"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(
        raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=sprawdz_przepisy.SLOWA_GUS, od=OD
    )
    assert raport.zmiany == []
    assert raport.ostrzezenia == []
    assert raport.sprawdzone == [
        f"kanał GUS komunikaty i obwieszczenia: pominięto 4 pozycje sprzed {OD[:10]} (kanał trzyma starsze wpisy)"
    ]


def test_rss_pozycja_z_okna_daje_zgloszenie_a_bez_daty_zostaje() -> None:
    """Pozycja publikowana w oknie dostaje zgłoszenie; bez czytelnej daty też, bo nie da się jej uznać za starą."""
    pozycje = (
        f'<item><title>Komunikat w sprawie przeciętnego wynagrodzenia w czwartym kwartale</title>'
        f"<pubDate>{DATA_W_OKNIE}</pubDate></item>"
        "<item><title>Obwieszczenie w sprawie przeciętnego wynagrodzenia w sektorze przedsiębiorstw</title></item>"
    )
    kanal = f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Fikcyjny</title>{pozycje}</channel></rss>'.encode()
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, kanal)
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(
        raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=sprawdz_przepisy.SLOWA_GUS, od=OD
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy (GUS komunikaty i obwieszczenia): Komunikat w sprawie przeciętnego wynagrodzenia w czwartym kwartale",
        "Przepisy (GUS komunikaty i obwieszczenia): Obwieszczenie w sprawie przeciętnego wynagrodzenia w sektorze przedsiębiorstw",
    ]
    assert raport.ostrzezenia == []


def test_zus_kanaly_bez_falszywych_trafien_a_trafienie_syntetyczne() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[0][0], _zloty("zus-aktualnosci-rss.xml"))
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[1][0], _zloty("zus-komunikaty-techniczne-rss.xml"))
    raport = _czujka.Raport()
    for adres, nazwa in sprawdz_przepisy.ADRESY_RSS_ZUS[:2]:
        sprawdz_przepisy.sprawdz_rss(raport, zrodla, adres=adres, nazwa=f"ZUS {nazwa}", frazy=sprawdz_przepisy.SLOWA_ZUS, od=OD)
    assert raport.zmiany == []
    assert len(raport.sprawdzone) == 2 and all("żadna nie pasuje" in w for w in raport.sprawdzone)
    # Roczny komunikat ZUS o wskaźnikach przechodzi filtr fraz i okna dat.
    zrodla_fikcyjny = FikcyjneZrodla()
    zrodla_fikcyjny.dodaj(
        sprawdz_przepisy.ADRESY_RSS_ZUS[0][0],
        kanal_rss("Wskaźniki i kwoty używane w ubezpieczeniach społecznych w 2027 r.", "Wakacje składkowe — zmiana formularza RWS"),
    )
    raport_fikcyjny = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(
        raport_fikcyjny, zrodla_fikcyjny, adres=sprawdz_przepisy.ADRESY_RSS_ZUS[0][0], nazwa="ZUS aktualności", frazy=sprawdz_przepisy.SLOWA_ZUS, od=OD
    )
    assert [z.tytul for z in raport_fikcyjny.zmiany] == ["Przepisy (ZUS aktualności): Wskaźniki i kwoty używane w ubezpieczeniach społecznych w 2027 r."]


def test_rss_w_zlym_ukladzie_daje_ostrzezenie() -> None:
    raport = _czujka.Raport()
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, b"<rss version=\"2.0\"><channel><title>t</title><item><title>x</title></rss>")
    sprawdz_przepisy.sprawdz_rss(raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS", frazy=sprawdz_przepisy.SLOWA_GUS, od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie jest poprawnym XML" in raport.ostrzezenia[0]
    raport_bez_kanalu = _czujka.Raport()
    zrodla_bez_kanalu = FikcyjneZrodla()
    zrodla_bez_kanalu.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, b"<rss version=\"2.0\"></rss>")
    sprawdz_przepisy.sprawdz_rss(
        raport_bez_kanalu, zrodla_bez_kanalu, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS", frazy=sprawdz_przepisy.SLOWA_GUS, od=OD
    )
    assert raport_bez_kanalu.zmiany == []
    assert len(raport_bez_kanalu.ostrzezenia) == 1 and "nie ma elementu `channel`" in raport_bez_kanalu.ostrzezenia[0]


def test_wydanie_z_okna_daje_zgloszenie_a_starsze_nie(bez_tokenu: None) -> None:
    """Próbka ma wydanie z okna delty i dwa opublikowane tuż przed oknem."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    assert [z.tytul for z in raport.zmiany] == ["Przepisy KSeF: nowe wydanie API 2.11.0"]
    assert "2026-12-02T14:30:32Z" in raport.zmiany[0].tresc
    assert "https://github.com/CIRFMF/ksef-api/releases/tag/2.11.0" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []
    assert raport.sprawdzone == ["wydania KSeF: pominięto 2 starszych wydań"]


def test_wydania_starsze_niz_okno_bez_zgloszen(bez_tokenu: None) -> None:
    """Okno zaczynające się za najnowszym wydaniem: czysty bieg bez zgłoszeń."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od="2027-01-01T00:00:00")
    assert raport.zmiany == []
    assert raport.ostrzezenia == []
    assert raport.sprawdzone == ["wydania KSeF: bez wydań od 2027-01-01 (3 starszych opublikowanych)"]


def test_szkice_i_wersje_wstepne_pomijane_nawet_w_oknie(bez_tokenu: None) -> None:
    dane = _zloty_json("ksef-api-releases.json")
    for wydanie in dane:
        wydanie["prerelease"] = True
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    assert raport.zmiany == []
    assert raport.ostrzezenia == []
    assert raport.sprawdzone == [f"wydania KSeF: bez wydań od {OD[:10]} (0 starszych opublikowanych)"]


def test_wydanie_bez_daty_daje_zgloszenie(bez_tokenu: None) -> None:
    """Wydania bez czytelnej daty nie da się uznać za stare, więc zostaje zgłoszone."""
    dane = _zloty_json("ksef-api-releases.json")
    del dane[0]["published_at"]
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    assert [z.tytul for z in raport.zmiany] == ["Przepisy KSeF: nowe wydanie API 2.11.0"]
    assert "data nieznana" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []


def test_puste_wydania_daja_ostrzezenie(bez_tokenu: None) -> None:
    """Repozytorium nie potrafi nie mieć wydań: pusta lista to zmiana układu, nie cisza."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, b"[]")
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie zawiera żadnego wydania" in raport.ostrzezenia[0]


def test_token_github_idzie_w_naglowku_wydani(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fikcyjny-token")
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, od=OD)
    # Próbka ma wydanie w oknie, więc przy poprawnym nagłówku jest jedno zgłoszenie.
    assert len(raport.zmiany) == 1 and raport.ostrzezenia == []
    assert zrodla.naglowki[0] is not None and zrodla.naglowki[0]["Authorization"] == "Bearer fikcyjny-token"


def test_zapisz_odnosniki_aktow_zapisuje_daty_i_odnosniki_z_metadanych(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapis bierze odnośniki zmieniające, t.j. i wykonawcze; `Akty zmienione` aktu bazowego to nie jego odnośniki."""
    plik = tmp_path / "przepisy_odnosniki.json"
    # Fixture `pamiec_odnosnikow` zapisuje pamięć pod tą samą ścieżką; ten test zaczyna od braku pliku.
    plik.unlink()
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(ELI_PIT),
        json.dumps(
            {
                "announcementDate": "1991-07-26",
                "entryIntoForce": "1992-01-01",
                "references": {
                    "Akty zmieniające": [{"id": "DU/2026/1800"}],
                    "Akty wykonawcze": [{"id": "DU/2026/1695"}],
                    "Inf. o tekście jednolitym": [{"id": "DU/2026/592"}],
                    "Akty zmienione": [{"id": "DU/1990/1"}],
                },
            }
        ),
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.zapisz_odnosniki_aktow(
        raport,
        zrodla,
        przyjete=frozenset({"DU/2026/1800", "DU/2026/1695", "DU/2026/592"}),
        akty={ELI_PIT: "test"},
    )
    assert sprawdz_przepisy.wczytaj_odnosniki(plik)[ELI_PIT] == sprawdz_przepisy.StanAktu(
        "1991-07-26", "1992-01-01", frozenset({"DU/2026/1800", "DU/2026/1695", "DU/2026/592"})
    )
    assert raport.ostrzezenia == []


def test_zapisz_odnosniki_bez_podanego_nowego_odmawia_i_nie_rusza_pliku(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Odnośnik DU/2026/1900, który wyszedł po ostatnim zgłoszeniu, nie trafia do pamięci bez podania w poleceniu.

    Dotąd `--zapisz-odnosniki` zapisywał wszystkie bieżące odnośniki, więc taki odnośnik wyciszył zgłoszenie na zawsze.
    """
    plik = tmp_path / "przepisy_odnosniki.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    sprawdz_przepisy.zapisz_odnosniki(
        {ELI_PIT: sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))}, plik
    )
    przed = plik.read_text(encoding="utf-8")
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800", "DU/2026/1900"]))
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(raport, zrodla, akty={ELI_PIT: "test"})

    assert plik.read_text(encoding="utf-8") == przed
    assert any("DU/2026/1900" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert raport.sprawdzone == []


def test_zapisz_odnosniki_z_podanym_nowym_zapisuje_go_do_pamieci(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Po obejrzeniu zgłoszenia DU/2026/1900 podany w poleceniu trafia do pamięci; DU/2026/1800 zostaje."""
    plik = tmp_path / "przepisy_odnosniki.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    sprawdz_przepisy.zapisz_odnosniki(
        {ELI_PIT: sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))}, plik
    )
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800", "DU/2026/1900"]))
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(
        raport, zrodla, przyjete=frozenset({"DU/2026/1900"}), akty={ELI_PIT: "test"}
    )

    assert sprawdz_przepisy.wczytaj_odnosniki(plik)[ELI_PIT].odnosniki == frozenset({"DU/2026/1800", "DU/2026/1900"})
    assert raport.ostrzezenia == []


def test_zapisz_odnosniki_z_literowka_w_poleceniu_nic_nie_zapisuje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Podany odnośnik, którego nie ma w metadanych, to błąd polecenia: plik nie powstaje."""
    plik = tmp_path / "przepisy_odnosniki.json"
    # Fixture `pamiec_odnosnikow` zapisuje pamięć pod tą samą ścieżką; asercja „plik nie powstaje” wymaga braku pliku.
    plik.unlink()
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800"]))
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(
        raport, zrodla, przyjete=frozenset({"DU/2026/9999"}), akty={ELI_PIT: "test"}
    )

    assert not plik.exists()
    assert any("DU/2026/9999" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


def test_zapisz_odnosniki_aktow_inicjuje_akt_spoza_pliku_bez_podawania(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plik ma pierwszy akt, lista dwa. Drugi dostaje wpis z całym bieżącym stanem odnośników, bez podawania w poleceniu.

    Dotąd jego odnośniki liczyły się jako nieprzyjęte, więc polecenie odmawiało zapisu, a czujka zalecała polecenie,
    które się nie udawało. Pierwszy akt zostaje bez zmian.
    """
    eli_vat = "DU/2004/535"
    plik = tmp_path / "przepisy_odnosniki.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    sprawdz_przepisy.zapisz_odnosniki(
        {ELI_PIT: sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))}, plik
    )
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800"]))
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(eli_vat),
        json.dumps(
            {
                "announcementDate": "2004-02-11",
                "entryIntoForce": "2004-05-01",
                "references": {
                    "Akty zmieniające": [{"id": "DU/2026/1901"}],
                    "Akty wykonawcze": [{"id": "DU/2026/1902"}],
                },
            }
        ),
    )
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(
        raport,
        zrodla,
        akty={ELI_PIT: "test", eli_vat: "test"},
    )

    stan = sprawdz_przepisy.wczytaj_odnosniki(plik)
    assert stan[ELI_PIT] == sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))
    assert stan[eli_vat] == sprawdz_przepisy.StanAktu(
        "2004-02-11", "2004-05-01", frozenset({"DU/2026/1901", "DU/2026/1902"})
    )
    assert raport.ostrzezenia == []
    assert f"{eli_vat}: zainicjowano wpis aktu w przepisy_odnosniki.json, odnośników: 2" in raport.sprawdzone


def test_zapisz_odnosniki_aktow_bez_pliku_nadal_odmawia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Brakujący plik to brak pamięci, nie poprawnie wczytany stan: nowe odnośniki bez podania nadal odmawiają."""
    plik = tmp_path / "brak.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800"]))
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(raport, zrodla, akty={ELI_PIT: "test"})

    assert not plik.exists()
    assert any("DU/2026/1800" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert raport.sprawdzone == []


def test_plik_odnosnikow_w_repo_ma_stan_kazdego_aktu_bazowego() -> None:
    """Plik zapisany `--zapisz-odnosniki`: bez wpisu aktu czujka ostrzega przy każdym biegu."""
    plik = Path(sprawdz_przepisy.__file__).resolve().parent / "przepisy_odnosniki.json"
    assert set(sprawdz_przepisy.wczytaj_odnosniki(plik)) == set(sprawdz_przepisy.wczytaj_akty())


def test_zmiana_ustawy_o_rynku_pracy_z_1728_nie_zglasza_ponownie_w_repo() -> None:
    """DU/2026/1728 zmienia ustawę o rynku pracy (DU/2025/620). Odnośnik zapisany w repo,
    więc bieg czujki nie zakłada zgłoszenia od nowa."""
    plik = Path(sprawdz_przepisy.__file__).resolve().parent / "przepisy_odnosniki.json"
    zapamietane = sprawdz_przepisy.wczytaj_odnosniki(plik)
    assert "DU/2026/1728" in zapamietane["DU/2025/620"].odnosniki
    referencje = {"Akty zmienione": [{"id": "DU/2025/620", "date": "2028-01-01"}]}
    dotkniete = sprawdz_przepisy.dotkniete_akty(
        referencje, sprawdz_przepisy.wczytaj_akty(), zapamietane, "DU/2026/1728"
    )
    assert dotkniete == []


# --- Przywrócone testy starego zasiewu (dane i oczekiwania z 9adab2a54) ---

PROBKI_FRAZ = (
    ("kwoty składki na ubezpieczenie zdrowotne", "eli-search-title-obw-zdrowotna.json"),
    ("minimalnego wynagrodzenia", "eli-search-title-min-wyn.json"),
    ("odsetek za zwłokę", "eli-search-title-odsetki.json"),
    ("budżetowa na rok", "eli-search-title-budzetowa.json"),
    ("wpłat na indywidualne konto zabezpieczenia emerytalnego", "eli-search-title-ikze-obw.json"),
    ("o prowizorium budżetowym", "eli-search-title-prowizorium.json"),
    ("odsetek ustawowych za opóźnienie w transakcjach handlowych", "eli-search-title-odsetki-handlowe.json"),
    ("przeciętnego miesięcznego wynagrodzenia w sektorze przedsiębiorstw", "eli-search-title-wynagrodzenie-gus.json"),
    ("kwoty ograniczenia rocznej podstawy wymiaru składek", "eli-search-title-kwoty-ograniczenia.json"),
    # Odpowiedź bez pozycji, pobrana z API 2027-01-01. Fraza pochodzi z danych przepisów (`koniec_zalezy_od`), nie z FRAZY_TYTULOW.
    ("końca okresu obowiązywania stawek podatku", "eli-search-title-koniec-okresu-stawek.json"),
    ("stawek podatku od towarów i usług", "eli-search-title-stawki-vat.json"),
    ("zwolnienia z obowiązku prowadzenia przy użyciu programów komputerowych", "eli-search-title-zwolnienia-jpk.json"),
    ("w sprawie przeciętnego wynagrodzenia w", "eli-search-title-przecietne-kwartalne-pfron.json"),
    ("przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej", "eli-search-title-przecietne-gospodarka-narodowa.json"),
)

ART_22P = "art. 22p ust. 1"

TJ_FIKCYJNY = "DU/2026/9999"

DZIEN_BIEGU = date(2026, 6, 15)

AKTY_BAZOWE_TESTOWE: dict[str, str] = {
    'DU/1991/350': 'ustawa o podatku dochodowym od osób fizycznych',
    'DU/2004/535': 'ustawa o podatku od towarów i usług',
    'DU/1998/887': 'ustawa o systemie ubezpieczeń społecznych',
    'DU/1997/776': 'ustawa o rehabilitacji zawodowej i społecznej oraz zatrudnianiu osób niepełnosprawnych',
    'DU/1994/163': 'ustawa o zakładowym funduszu świadczeń socjalnych',
    'DU/2004/2135': 'ustawa o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych',
    'DU/1992/86': 'ustawa o podatku dochodowym od osób prawnych',
    'DU/1997/926': 'ustawa - Ordynacja podatkowa',
    'DU/1998/930': 'ustawa o zryczałtowanym podatku dochodowym od niektórych przychodów osiąganych przez osoby fizyczne',
    'DU/1994/591': 'ustawa o rachunkowości',
    'DU/1995/702': 'ustawa o zasadach ewidencji i identyfikacji podatników i płatników',
    'DU/2018/646': 'ustawa - Prawo przedsiębiorców',
    'DU/2018/2215': 'ustawa o pracowniczych planach kapitałowych',
    'DU/2025/1299': 'rozporządzenie o prowadzeniu podatkowej księgi przychodów i rozchodów',
    'DU/2002/1679': 'ustawa o minimalnym wynagrodzeniu za pracę',
    'DU/2025/620': 'ustawa o rynku pracy i służbach zatrudnienia',
    'DU/2018/2192': 'ustawa o Funduszu Solidarnościowym',
    'DU/2006/1121': 'ustawa o ochronie roszczeń pracowniczych w razie niewypłacalności pracodawcy',
    'DU/2002/1673': 'ustawa o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych',
    'DU/2002/1692': 'rozporządzenie o różnicowaniu stopy procentowej składki na ubezpieczenie wypadkowe',
    'DU/2003/2255': 'ustawa o świadczeniach rodzinnych',
    'DU/1999/636': 'ustawa o świadczeniach pieniężnych z ubezpieczenia społecznego w razie choroby i macierzyństwa',
    'DU/2013/403': 'ustawa o przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych',
    'DU/2024/1915': 'ustawa o zmianie ustawy o świadczeniach opieki zdrowotnej (art. 4, rok składkowy 2025)',
    'DU/2022/1377': 'rozporządzenie o wynagrodzeniu płatnika i inkasenta z tytułu terminowego wpłacania podatków',
    'DU/2016/932': 'rozporządzenie o przesyłaniu ksiąg podatkowych za pomocą środków komunikacji elektronicznej',
    'DU/2025/1294': 'rozporządzenie o prowadzeniu ewidencji przychodów w ryczałcie',
    'DU/2021/2105': 'ustawa o zmianie ustawy o PIT, ustawy o CIT oraz niektórych innych ustaw',
    'DU/2026/1585': 'ustawa o zmianie ustawy o PIT, ustawy o CIT i ustawy o zryczałtowanym podatku dochodowym',
    'DU/2026/1584': 'ustawa o wsparciu przedsiębiorców sektorów energochłonnych (art. 24: art. 38ae ustawy o CIT)',
    'DU/2026/1354': 'ustawa o zmianie ustawy o podatkach i opłatach lokalnych, ustawy o PIT oraz ustawy o PCC',
    'DU/2026/1713': 'ustawa o zmianie ustawy o świadczeniach opieki zdrowotnej finansowanych ze środków publicznych oraz niektórych innych ustaw (uchylenie art. 81 ust. 2n–2p)',
    'DU/2022/2185': 'ustawa o zmianie niektórych ustaw w celu uproszczenia procedur administracyjnych',
    'DU/2025/1815': 'rozporządzenie o korzystaniu z Krajowego Systemu e-Faktur',
    'DU/2025/1740': 'rozporządzenie o przypadkach, w których nie ma obowiązku wystawiania faktur ustrukturyzowanych',
    'DU/2019/1988': 'rozporządzenie o szczegółowym zakresie danych w deklaracjach podatkowych i ewidencji VAT',
    'DU/1974/141': 'ustawa - Kodeks pracy',
    'DU/1998/1005': 'rozporządzenie o wysokości i trybie wypłaty wynagrodzenia płatnikom składek z tytułu zadań z ubezpieczenia społecznego',
    'DU/1997/14': 'rozporządzenie o urlopie wypoczynkowym i ekwiwalencie pieniężnym za urlop',
    'DU/2024/1902': 'rozporządzenie o zwolnieniach z obowiązku prowadzenia ewidencji sprzedaży przy zastosowaniu kas rejestrujących',
    'DU/2013/167': 'rozporządzenie o należnościach przysługujących pracownikowi z tytułu podróży służbowej',
    'DU/1997/769': 'ustawa o Krajowym Rejestrze Sądowym',
    'DU/2000/959': 'ustawa o podatku od czynności cywilnoprawnych',
    'DU/2018/723': 'ustawa o przeciwdziałaniu praniu pieniędzy oraz finansowaniu terroryzmu',
    'DU/2000/1037': 'ustawa - Kodeks spółek handlowych',
    'DU/2018/647': 'ustawa o Centralnej Ewidencji i Informacji o Działalności Gospodarczej i Punkcie Informacji dla Przedsiębiorcy',
    'DU/2004/1205': 'ustawa o indywidualnych kontach emerytalnych oraz indywidualnych kontach zabezpieczenia emerytalnego',
    'DU/2008/1656': 'ustawa o emeryturach pomostowych',
    'DU/2018/2244': 'ustawa o zmianie niektórych ustaw w celu wprowadzenia uproszczeń dla przedsiębiorców w prawie podatkowym i gospodarczym',
}

def _akt_nie_jest_obwieszczeniem(wpis: dict) -> bool:
    """Wpis weryfikacji to akt, a nie obwieszczenie o tekście jednolitym: taki wpis niesie
    tytuł „Obwieszczenie…” albo flagę `ma_tekst_jednolity`."""
    return not wpis["tytul"].startswith("Obwieszczenie") and wpis["ma_tekst_jednolity"] is False

def _frazy(fraza: str) -> list:
    """Frazy, z którymi biegnie czujka: stała lista i frazy z `koniec_zalezy_od` danych (ich nie ma w FRAZY_TYTULOW)."""
    return [f for f in (*sprawdz_przepisy.FRAZY_TYTULOW, *sprawdz_przepisy.frazy_z_danych()) if f.fraza == fraza]

def _ordynacja_art81() -> str:
    return _zloty_tekst("ordynacja-art81-fragment.txt")

def _pamiec_pusta() -> dict:
    """Pamięć odnośników bez zapamiętanych pozycji: każdy odnośnik aktu bazowego jest nowy."""
    return {eli: sprawdz_przepisy.StanAktu(None, None, frozenset()) for eli in AKTY_BAZOWE_TESTOWE}

def _pamiec_jak_w_rejestrze() -> dict:
    """Pamięć, jaką zapisuje `--zapisz-odnosniki` po obejrzeniu zmian: odnośniki z datą przed oknem `OD`
    są w niej od dawna, więc nie wracają jako nowe. Odnośnik z datą od `OD` albo bez daty zostaje poza pamięcią."""
    pamiec = _pamiec_pusta()
    for strona in ("eli-changes-acts-since.json", "eli-changes-acts-since-strona2.json"):
        for pozycja in _zloty_json(strona)["items"]:
            zmiana = pozycja.get("ELI")
            for klucz in sprawdz_przepisy.KLUCZE_ODNOSNIKOW:
                for odnosnik in (pozycja.get("references") or {}).get(klucz) or []:
                    akt, data = odnosnik.get("id"), odnosnik.get("date")
                    if akt in pamiec and isinstance(data, str) and data[:10] < OD[:10]:
                        stan = pamiec[akt]
                        pamiec[akt] = sprawdz_przepisy.StanAktu(stan.z_dnia, stan.w_zyciu_od, stan.odnosniki | {zmiana})
    return pamiec

SZABLON_POZYCJI = "eli-search-title-min-wyn.json"


def _probka_z_pozycja(plik: str) -> dict:
    """Odpowiedź z pierwszą pozycją. Próbka bez pozycji (pusta odpowiedź wyszukiwarki) nie ma czego przepisać,
    więc dostaje jedną pozycję z `SZABLON_POZYCJI` i licznik 1."""
    dane = _zloty_json(plik)
    if dane["items"]:
        return dane
    return {"count": 1, "totalCount": 1, "items": [_zloty_json(SZABLON_POZYCJI)["items"][0]]}


def _wzor_fikcyjny(pozycja: dict, eli: str) -> dict:
    """Pozycja z próbki z identyfikatorem `eli` spoza `znane`; podstawa i daty zostają z próbki."""
    return {**pozycja, "ELI": eli, "displayAddress": "Dz.U. 2099 poz. 1"}


def _pozycja_fikcyjna(plik: str, eli: str) -> bytes:
    """Odpowiedź wyszukiwania z pierwszą pozycją przepisaną na `eli`; licznik zgadza się z listą (`_probka_z_pozycja`)."""
    dane = _probka_z_pozycja(plik)
    dane["items"][0] = _wzor_fikcyjny(dane["items"][0], eli)
    return json.dumps(dane).encode()

def _pozycja_zmiany(eli: str, referencje: dict) -> dict:
    return {
        "ELI": eli,
        "title": f"Akt {eli}",
        "displayAddress": f"Dz.U. {eli}",
        "status": "obowiązujący",
        "type": "Ustawa",
        "references": referencje,
    }

def _szczegoly_fikcyjne(plik: str, eli: str) -> bytes:
    """Szczegóły tego samego aktu: cała pozycja z próbki, a nie sam wycinek `references`."""
    return json.dumps(_wzor_fikcyjny(_probka_z_pozycja(plik)["items"][0], eli)).encode()

def _tj_pozycja(*, nowelizacje_po: list[str] | None = None) -> dict:
    referencje: dict = {"Tekst jednolity dla aktu": [{"id": ELI_PIT, "date": "2026-12-01"}]}
    if nowelizacje_po:
        referencje["Nowelizacje po tekście jednolitym"] = [{"id": eli} for eli in nowelizacje_po]
    return _pozycja_zmiany(TJ_FIKCYJNY, referencje)

def _zloty_tekst(nazwa: str) -> str:
    return (KATALOG_DANYCH / nazwa).read_text(encoding="utf-8")

def _zmiana_w_oknie(pozycja: dict) -> FikcyjneZrodla:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps({"items": [pozycja], "totalCount": 1}))
    return zrodla

def zrodla_zmian_eli() -> FikcyjneZrodla:
    """Obie strony prawdziwej odpowiedzi zmian ELI: pełna pierwsza i resztka."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), _zloty("eli-changes-acts-since.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD, offset=200), _zloty("eli-changes-acts-since-strona2.json"))
    return zrodla

def zrodla_zlote() -> FikcyjneZrodla:
    """Wszystkie źródła biegu pełnego na złotych próbkach.

    Zmiany ELI są podane w dwóch prawdziwych stronach, więc bieg czyta je do
    końca bez ostrzeżenia. Kanał GUS i wydania KSeF mają w próbkach pozycje
    sprzed okna, które bieg pomija, więc liczby zgłoszeń odpowiadają biegowi
    na prawdziwych źródłach z tą samą historią.
    """
    zrodla = zrodla_zmian_eli()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _zloty("eli-search-title-min-wyn.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("odsetek za zwłokę"), _zloty("eli-search-title-odsetki.json"))
    zrodla.dodaj(
        sprawdz_przepisy.adres_szukania("stawki odsetek za zwłokę od zaległości podatkowych"),
        _zloty("eli-search-title-stawki-odsetki.json"),
    )
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("MP/2026/1163"), _zloty("eli-act-details-MP-2026-1163.json"))
    for fraza, plik in PROBKI_FRAZ:
        zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _zloty(plik))
    # Szczegóły rozporządzenia o minimalnym wynagrodzeniu na 2027 nie mają
    # próbki; podstawę art. 2 ust. 5 pokazuje już próbka wyszukiwania.
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow("DU/2026/1213"),
        json.dumps({"ELI": "DU/2026/1213", "references": {"Podstawa prawna z art.": [{"id": "DU/2002/1679", "art": "art. 2 ust. 5"}]}}).encode(),
    )
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, _zloty("gus-komunikaty-rss.xml"))
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[0][0], _zloty("zus-aktualnosci-rss.xml"))
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[1][0], _zloty("zus-komunikaty-techniczne-rss.xml"))
    # Trzeci kanał ZUS (bieżące wyjaśnienia) nie ma złotej próbki.
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[2][0], kanal_rss("Fikcyjne wyjaśnienie komórki merytorycznej"))
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    return zrodla


@pytest.fixture
def pamiec_z_zasiewu(pamiec_odnosnikow: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Zestaw starego zasiewu testów: pamięć odnośników z rejestru, akty bazowe z `AKTY_BAZOWE_TESTOWE`.

    Bieżący `akty.toml` ma inny zestaw aktów, więc oczekiwania przepisane ze starego zasiewu czytają
    ten zestaw. Kontrole danych przepisów i certyfikatu MF doszły po zasiewie: ich wynik zależy od dzisiejszej
    daty i bieżących plików, więc w tych testach są wyłączone. Certyfikat ma testy w `test_scripts_certyfikat_mf.py`,
    a kontrola danych przepisów nie ma tu własnego testu.
    """
    sprawdz_przepisy.zapisz_odnosniki(_pamiec_jak_w_rejestrze(), pamiec_odnosnikow)
    monkeypatch.setattr(sprawdz_przepisy, "wczytaj_akty", lambda *_a, **_k: dict(AKTY_BAZOWE_TESTOWE))
    monkeypatch.setattr(sprawdz_przepisy, "sprawdz_dane", lambda *_a, **_k: None)
    monkeypatch.setattr(sprawdz_przepisy, "sprawdz_certyfikat_mf", lambda *_a, **_k: None)


@pytest.fixture
def rejestr_22p(monkeypatch: pytest.MonkeyPatch) -> None:
    """Klucz `pit_koszty_bez_rachunku` z jednostką art. 22p ust. 1 PIT, którego nie ma w `przepisy/dane`.

    Testy nowego tekstu jednolitego i nowelizacji potrzebują klucza z tym miejscem w akcie, żeby zgłoszenie
    go wymieniło. Atrapa dotyczy tylko DU/1991/350; pozostałe akty czytają prawdziwe dane.
    """
    oryginalne = sprawdz_przepisy._podstawy_aktu

    def podstawy(eli: str, katalog: Path):
        if eli == ELI_PIT:
            return {"pit_koszty_bez_rachunku": [ART_22P]}, {}
        return oryginalne(eli, katalog)

    monkeypatch.setattr(sprawdz_przepisy, "_podstawy_aktu", podstawy)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_zmiany_eli_czytane_po_stronach_az_do_totalcount() -> None:
    """Próbka to pełna pierwsza strona (200 pozycji) i resztka (5): obie muszą zostać pobrane."""
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert zrodla.odebrane == [sprawdz_przepisy.adres_zmian(OD), sprawdz_przepisy.adres_zmian(OD, offset=200)]
    assert raport.ostrzezenia == []
    assert len(raport.zmiany) == 7, [z.tytul for z in raport.zmiany]
    # Dwie nowelizacje leżą na drugiej stronie: bez czytania do końca ich nie ma.
    assert any("(DU/2026/1605)" in z.tresc for z in raport.zmiany)
    assert any("(DU/2026/1609)" in z.tresc for z in raport.zmiany)
    assert raport.sprawdzone[-1] == f"zmiany ELI od {OD}: 205 zmian, 7 dotyka aktów z listy"


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_niedostepna_druga_strona_ostrzezenie_a_pierwsza_dzieje() -> None:
    zrodla = zrodla_zmian_eli()
    zrodla.bez(sprawdz_przepisy.adres_zmian(OD, offset=200))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "wczytano 200 zmian" in raport.ostrzezenia[0]
    # Zgłoszenia z pierwszej strony zostają; z resztki nie ma nikogo.
    assert len(raport.zmiany) == 5
    assert all("(DU/2026/1605)" not in z.tresc and "(DU/2026/1609)" not in z.tresc for z in raport.zmiany)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_granica_stron_zmian_daje_ostrzezenie(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rejestr podający więcej stron, niż czujka czyta, nie przechodzi za pełny bieg."""
    monkeypatch.setattr(sprawdz_przepisy, "MAX_STRON_ZMIAN", 2)
    pozycja = {
        "ELI": "DU/2026/1098",
        "displayAddress": "Dz.U. 2026 poz. 1098",
        "status": "obowiązujący",
        "references": {"Akty zmienione": [{"id": "DU/1998/930", "date": "2027-01-01"}]},
    }
    pelna = {"count": 200, "items": [dict(pozycja) for _ in range(200)], "totalCount": 10_000, "searchQuery": {}}
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps(pelna).encode())
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD, offset=200), json.dumps({**pelna, "offset": 200}).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "przerwano po 2 stronach" in raport.ostrzezenia[0]


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_niedostepny_rejestr_zmian_daje_ostrzezenie() -> None:
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, FikcyjneZrodla(), od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "pominięto zmiany ELI" in raport.ostrzezenia[0]


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_zmiany_w_zlym_jsonie_daja_ostrzezenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), b"to nie jest json")
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie jest dokumentem JSON" in raport.ostrzezenia[0]


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_zmieniajacy_trzy_akty_bazowe_daje_jedno_zgloszenie() -> None:
    """DU/2026/1585 zmienia trzy akty bazowe od tej samej daty: jedno zgłoszenie, trzy wiersze."""
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    tytuly = [z.tytul for z in raport.zmiany]
    assert sum("zmiana Dz.U. 2026 poz. 1585, wejście w życie 2027-01-01" in t for t in tytuly) == 1
    tresc = next(z.tresc for z in raport.zmiany if "(DU/2026/1585)" in z.tresc)
    assert tresc.count("zmienia, data odnośnika 2027-01-01") == 3
    assert "`DU/1998/930`" in tresc and "`DU/1992/86`" in tresc and "`DU/1991/350`" in tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_zmieniajacy_vat_daje_klucz_rejestru_w_tresci() -> None:
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    zmiana = next(z for z in raport.zmiany if "(DU/2026/1556)" in z.tresc)
    assert "`DU/2004/535`" in zmiana.tresc
    assert "zmienia, data odnośnika 2026-12-10" in zmiana.tresc
    # Tytuł niesie wejście w życie nowelizacji, a data aktu bazowego (2004 r.) jest tylko w treści.
    assert "zmiana Dz.U. 2026 poz. 1556, wejście w życie 2026-12-10" in zmiana.tytul
    assert "2004" not in zmiana.tytul
    assert "`limit_zwolnienia_vat_art113`" in zmiana.tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_zmieniajacy_ryczalt_wymienia_klucze_z_jednostkami() -> None:
    """Zmiana ustawy o ryczałcie wymienia każdy klucz z `podstawy` DU/1998/930 wraz z miejscem w akcie.

    Oczekiwane miejsca są zapisane ręcznie z art. 12 ust. 1 ustawy o zryczałtowanym podatku, nie wyliczone funkcją czujki.
    """
    pozycja = {
        "ELI": "DU/2026/1800",
        "displayAddress": "Dz.U. 2026 poz. 1800",
        "status": "obowiązujący",
        "type": "Ustawa",
        "title": "Ustawa zmieniająca ustawę o zryczałtowanym podatku dochodowym",
        "references": {"Akty zmienione": [{"id": "DU/1998/930", "date": "2026-12-10"}]},
    }
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps({"count": 1, "items": [pozycja], "totalCount": 1}).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.zmiany) == 1
    tresc = raport.zmiany[0].tresc
    oczekiwane = {
        "ryczalt_stawka_pkt_1": ("art. 12 ust. 1 pkt 1", "art. 12 ust. 1 pkt 1 lit. a"),
        "ryczalt_stawka_pkt_2": ("art. 12 ust. 1 pkt 2",),
        "ryczalt_stawka_pkt_2a": ("art. 12 ust. 1 pkt 2a",),
        "ryczalt_stawka_pkt_2b": ("art. 12 ust. 1 pkt 2b",),
        "ryczalt_stawka_pkt_3": ("art. 12 ust. 1 pkt 3",),
        "ryczalt_stawka_pkt_5": ("art. 12 ust. 1 pkt 5",),
        "ryczalt_stawka_pkt_6": ("art. 12 ust. 1 pkt 6",),
        "ryczalt_stawka_pkt_7": ("art. 12 ust. 1 pkt 7",),
        "ryczalt_stawka_pkt_1b": ("art. 12 ust. 1 pkt 1 lit. b",),
        "ryczalt_stawka_pkt_4_niska": ("art. 12 ust. 1 pkt 4",),
        "ryczalt_stawka_pkt_4_wysoka": ("art. 12 ust. 1 pkt 4",),
        "ryczalt_stawka_pkt_4_powiazany": ("art. 12 ust. 1 pkt 4",),
    }
    for klucz, miejsca in oczekiwane.items():
        assert f"`{klucz}` ({'; '.join(miejsca)})" in tresc
    assert tresc.count("`ryczalt_stawka_pkt_") == len(oczekiwane)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_powtorzony_wpis_zlozony_w_jedno_zgloszenie() -> None:
    """Ten sam akt podany w rejestrze dwukrotnie dostaje jedno zgłoszenie i dopisek w logu."""
    zrodla = zrodla_zmian_eli()
    dane = _zloty_json("eli-changes-acts-since-strona2.json")
    dane["items"].append(next(i for i in dane["items"] if i.get("ELI") == "DU/2026/1605"))
    dane["count"] = len(dane["items"])
    dane["totalCount"] = 206
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD, offset=200), json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert sum("(DU/2026/1605)" in z.tresc for z in raport.zmiany) == 1
    assert any("powtórzonych wpisów" in s for s in raport.sprawdzone)
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_stara_nowelizacja_podbita_w_rejestrze_nie_daje_zgloszenia() -> None:
    """DU/2021/2376 i DU/2020/568 zmieniały akt bazowy latami temu; rejestr podbił ich metadane.

    Odnośnik zapamiętany w rejestrze nie wraca zgłoszeniem bieg po biegu, bo pamięć o nim już jest.
    Nowelizacja z datą w oknie zostaje.
    """
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any("(DU/2021/2376)" in z.tresc for z in raport.zmiany)
    assert not any("(DU/2020/568)" in z.tresc for z in raport.zmiany)
    assert any("(DU/2026/1556)" in z.tresc for z in raport.zmiany)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_nowelizacja_z_moca_wsteczna_spoza_pamieci_daje_zgloszenie() -> None:
    """Ustawa ogłoszona w oknie z mocą od 1 stycznia: ELI podaje datę zmiany sprzed okna, a odnośnika nie ma
    w pamięci. To nowość, więc zgłoszenie musi się pojawić; data sprzed okna dawniej zamykała sprawę po cichu."""
    zrodla = zrodla_zmian_eli()
    dane = _zloty_json("eli-changes-acts-since.json")
    zmiana = next(i for i in dane["items"] if i.get("ELI") == "DU/2026/1556")
    for odnosnik in zmiana["references"]["Akty zmienione"]:
        odnosnik["date"] = "2026-01-01"
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD, zapamietane=_pamiec_pusta())
    assert any("(DU/2026/1556)" in z.tresc for z in raport.zmiany)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_metadane_aktu_bazowego_bez_nowego_odnosnika_nie_daja_zgloszenia() -> None:
    """Metadane samego aktu bazowego (w próbce zmienione 2026-12-03) bez nowego odnośnika to wpis w logu."""
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any("(DU/1991/350)" in z.tresc for z in raport.zmiany)
    assert any("metadane aktu DU/1991/350 w rejestrze zmian" in s and "bez zgłoszenia z tej pozycji" in s for s in raport.sprawdzone)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_status_poza_zgloszeniowym_pomija_akt_zmieniajacy() -> None:
    zrodla = zrodla_zmian_eli()
    dane = _zloty_json("eli-changes-acts-since.json")
    next(i for i in dane["items"] if i.get("ELI") == "DU/2026/1556")["status"] = "akt objęty tekstem jednolitym"
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any("(DU/2026/1556)" in z.tresc for z in raport.zmiany)
    assert any(
        "pominięto Dz.U. 2026 poz. 1556" in s and "akt objęty tekstem jednolitym" in s for s in raport.sprawdzone
    )
    assert len(raport.zmiany) == 6


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_obwieszczenie_zdrowotne_z_probki_bez_zgloszen() -> None:
    """Pierwsza strona frazy z 15.12.2026 jest w `znane`, więc próbka nie daje zgłoszenia."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("kwoty składki na ubezpieczenie zdrowotne"))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_obwieszczenie_zdrowotne_fikcyjna_pozycja_daje_zgloszenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _pozycja_fikcyjna("eli-search-title-obw-zdrowotna.json", "DU/2099/1"))
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("DU/2099/1"), _szczegoly_fikcyjne("eli-search-title-obw-zdrowotna.json", "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("kwoty składki na ubezpieczenie zdrowotne"))
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: nowy akt dla frazy „kwoty składki na ubezpieczenie zdrowotne” — Dz.U. 2099 poz. 1 (DU/2099/1)"
    ]
    assert "art. 30c ust. 2c" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_rozporzadzenie_min_wyn_z_probki_bez_zgloszen() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _zloty("eli-search-title-min-wyn.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("minimalnego wynagrodzenia"))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_rozporzadzenie_min_wyn_fikcyjna_pozycja_daje_zgloszenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _pozycja_fikcyjna("eli-search-title-min-wyn.json", "DU/2099/1"))
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("DU/2099/1"), _szczegoly_fikcyjne("eli-search-title-min-wyn.json", "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("minimalnego wynagrodzenia"))
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: nowy akt dla frazy „minimalnego wynagrodzenia” — Dz.U. 2099 poz. 1 (DU/2099/1)"
    ]
    # Wejście w życie i podstawa prawna z próbki.
    assert "2027-01-01" in raport.zmiany[0].tresc
    assert "art. 2 ust. 5" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_odsetki_bez_falszywych_trafien() -> None:
    """Pierwsza strona frazy o 172 pozycjach: wszystkie akty są już znane."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("odsetek za zwłokę"), _zloty("eli-search-title-odsetki.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == "odsetek za zwłokę"])
    assert raport.zmiany == []
    assert len(raport.sprawdzone) == 1 and "bez nowych aktów (5 pozycji)" in raport.sprawdzone[0]
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_stawki_odsetek_bez_falszywych_trafien() -> None:
    """Pierwsza strona obwieszczenia o stawce: wszystkie akty są już znane."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szukania("stawki odsetek za zwłokę od zaległości podatkowych"),
        _zloty("eli-search-title-stawki-odsetki.json"),
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(
        raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza.startswith("stawki odsetek")]
    )
    assert raport.zmiany == []
    assert len(raport.sprawdzone) == 1 and "bez nowych aktów (5 pozycji)" in raport.sprawdzone[0]
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_stawki_odsetek_nowe_obwieszczenie_daje_zgloszenie() -> None:
    """Obwieszczenie spoza `znane` na pierwszej stronie frazy to zgłoszenie: tak czujka
    pilnuje następnej stawki po obwieszczeniu z 10.03.2026."""
    pierwsza = json.loads(_zloty("eli-search-title-stawki-odsetki.json"))
    pierwsza["items"][0]["ELI"] = "MP/2027/1"
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szukania("stawki odsetek za zwłokę od zaległości podatkowych"),
        json.dumps(pierwsza).encode(),
    )
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow("MP/2027/1"),
        json.dumps({"ELI": "MP/2027/1", "references": {"Podstawa prawna z art.": [{"id": "DU/1997/926", "art": "art. 56d"}]}}).encode(),
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(
        raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza.startswith("stawki odsetek")]
    )
    assert len(raport.zmiany) == 1
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_niedostepne_szczegoly_ostrzezenie_a_zgloszenie_zostaje() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _pozycja_fikcyjna("eli-search-title-obw-zdrowotna.json", "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("kwoty składki na ubezpieczenie zdrowotne"))
    assert len(raport.zmiany) == 1
    assert len(raport.ostrzezenia) == 1 and "szczegóły DU/2099/1 niedostępne" in raport.ostrzezenia[0]
    # Podstawa prawna z wyniku wyszukiwania ratuje treść zgłoszenia.
    assert "art. 30c ust. 2c" in raport.zmiany[0].tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_zglos_uzywa_etykiety_przepisy_i_blokuje_duplikat() -> None:
    raport = _czujka.Raport(
        zmiany=[
            _czujka.Zmiana("ELI", "Przepisy: jedno", "Treść pierwsza"),
            _czujka.Zmiana("GUS", "Przepisy: drugie", "Treść druga"),
        ]
    )
    gh = FikcyjnyGh(otwarte=["Przepisy: drugie"])
    utworzone = _czujka.zglos(raport, gh, etykieta="przepisy")
    assert utworzone == ["Przepisy: jedno"]
    assert gh.wywolania[0] == ("issue", "list", "--state", "open", "--limit", "1000", "--json", "number,title")
    assert ("issue", "create", "--label", "przepisy", "--title", "Przepisy: jedno", "--body", "Treść pierwsza") in gh.wywolania
    assert sum("już otwarte" in w for w in raport.sprawdzone) == 1


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pelny_bieg_na_zlotych_probkach_kod_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pełny bieg: 15 zmian (14 z ELI, 1 wydanie KSeF), zero zgłoszeń o frazach, zero ostrzeżeń, kod 0.

    Próbki fraz to pierwsze strony wyników z 15.12.2026, więc ich pozycje są w `znane`.
    Cztery komunikaty GUS i dwa starsze wydania KSeF wiszą w próbkach sprzed okna
    i zostają pominięte.
    """
    zrodla = zrodla_zlote()
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", zrodla)
    assert sprawdz_przepisy.main(["--od", OD]) == 0
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD, dzisiaj=DZIEN_BIEGU)
    assert raport.ostrzezenia == []
    assert len(raport.zmiany) == 8, [z.tytul for z in raport.zmiany]
    assert sum(z.zrodlo == "ELI Sejmu: zmiany aktów" for z in raport.zmiany) == 7
    assert sum(z.zrodlo == "ELI Sejmu: wyszukiwanie po tytułach" for z in raport.zmiany) == 0
    assert sum(z.zrodlo.startswith("RSS:") for z in raport.zmiany) == 0
    assert sum(z.zrodlo == "GitHub: CIRFMF/ksef-api (wydania)" for z in raport.zmiany) == 1


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_niedostepny_kanal_ostrzezenie_a_pozostale_zgloszenia_utworzone() -> None:
    zrodla = zrodla_zlote()
    zrodla.bez(sprawdz_przepisy.ADRES_RSS_GUS)
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD, dzisiaj=DZIEN_BIEGU)
    assert len(raport.ostrzezenia) == 1 and "pominięto kanał GUS" in raport.ostrzezenia[0]
    assert len(raport.zmiany) == 8
    gh = FikcyjnyGh(otwarte=[])
    utworzone = _czujka.zglos(raport, gh, etykieta="przepisy")
    assert len(utworzone) == 8
    assert gh.wywolania[-1][:2] == ("issue", "create")


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_main_zwraca_jeden_gdy_zrodla_niedostepne(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bieg bez sprawnego źródła nie może być zielony, choć zgłoszeń też brak."""
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", FikcyjneZrodla())
    assert sprawdz_przepisy.main(["--od", OD]) == 1


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pelny_bieg_odpytuje_kazde_zrodlo_i_zapisuje_wynik_kazdej_kontroli(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pełny bieg czyta każde źródło (ELI, frazy tytułów, trzy kanały ZUS, GUS, KSeF) i zostawia wpis
    o certyfikacie. Liczba zgłoszeń tego nie pokaże: zera z kontroli też dają zero."""
    zrodla = zrodla_zlote()
    # Fixtura zasiewu wyłącza kontrolę certyfikatu; ten test ma zapisać jej wpis, więc przywraca prawdziwą.
    monkeypatch.setattr(sprawdz_przepisy, "sprawdz_certyfikat_mf", SPRAWDZ_CERTYFIKAT_MF)
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD, dzisiaj=DZIEN_BIEGU)
    wymagane = {
        sprawdz_przepisy.adres_zmian(OD),
        sprawdz_przepisy.ADRES_RSS_GUS,
        sprawdz_przepisy.ADRES_RELEASEY_KSEF,
        *(adres for adres, _nazwa in sprawdz_przepisy.ADRESY_RSS_ZUS),
        *(sprawdz_przepisy.adres_szukania(fraza.fraza) for fraza in sprawdz_przepisy.FRAZY_TYTULOW),
    }
    assert wymagane <= set(zrodla.odebrane)
    assert any(wpis.startswith("certyfikat MF mf-prod.pem:") for wpis in raport.sprawdzone)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_main_z_zglos_tworzy_zgloszenia_z_etykieta_przepisy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Krok `czujka-przepisy.yml` woła `main --zglos`: każda zmiana trafia do `gh issue create --label przepisy`.
    Bez `--zglos` `main` nie woła `gh`. Atrapa dostaje tylko wywołania `gh`; `openssl` z sprawdzania certyfikatu
    idzie do prawdziwego programu."""
    zrodla = zrodla_zlote()
    sprawdz_oryginalny = sprawdz_przepisy.sprawdz
    monkeypatch.setattr(
        sprawdz_przepisy,
        "sprawdz",
        lambda _pobierz, od=None: sprawdz_oryginalny(zrodla, od=od, dzisiaj=DZIEN_BIEGU),
    )
    gh = FikcyjnyGh(otwarte=[])
    uruchom_oryginalny = subprocess.run

    def rozdziel(polecenie, *args, **kwargs):
        if polecenie[0] == "gh":
            return gh(*polecenie[1:])
        return uruchom_oryginalny(polecenie, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", rozdziel)
    assert sprawdz_przepisy.main(["--od", OD]) == 0
    assert gh.wywolania == []
    assert sprawdz_przepisy.main(["--od", OD, "--zglos"]) == 0
    tworzenie = [w for w in gh.wywolania if w[:2] == ("issue", "create")]
    oczekiwane = sorted(z.tytul for z in sprawdz_oryginalny(zrodla, od=OD, dzisiaj=DZIEN_BIEGU).zmiany)
    assert len(oczekiwane) == 8
    assert len(tworzenie) == 8
    assert all(w[w.index("--label") + 1] == "przepisy" for w in tworzenie)
    assert sorted(w[w.index("--title") + 1] for w in tworzenie) == oczekiwane


@pytest.mark.parametrize(("fraza", "plik"), PROBKI_FRAZ)
@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_probka_frazy_bez_zgloszen(fraza: str, plik: str) -> None:
    """Każda pozycja pierwszej strony z 15.12.2026 jest w `znane` swojej frazy."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _zloty(plik))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy(fraza))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


@pytest.mark.parametrize(("fraza", "plik"), PROBKI_FRAZ)
@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pozycja_spoza_znane_daje_zgloszenie_w_kazdej_frazie(fraza: str, plik: str) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _pozycja_fikcyjna(plik, "DU/2099/1"))
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("DU/2099/1"), _szczegoly_fikcyjne(plik, "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy(fraza))
    assert len(raport.zmiany) == 1 and raport.zmiany[0].tytul.endswith("(DU/2099/1)")
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pusta_odpowiedz_wyszukiwarki_nie_jest_ostrzezeniem() -> None:
    """Licznik 0 i pusta lista to poprawna odpowiedź: fraza nie ma nowych aktów, więc bez ostrzeżenia."""
    fraza = "końca okresu obowiązywania stawek podatku"
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _zloty("eli-search-title-koniec-okresu-stawek.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=[sprawdz_przepisy.FrazaTytulow(fraza, "test", frozenset())])
    assert raport.ostrzezenia == []
    assert raport.zmiany == []
    assert any("nie zwróciła pozycji" in wpis for wpis in raport.sprawdzone)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pusta_odpowiedz_przy_znanych_aktach_daje_ostrzezenie() -> None:
    """Fraza ze znanymi aktami i pustą odpowiedzią to zmiana źródła, nie cisza: ostrzeżenie, a nie zielony bieg."""
    fraza = "końca okresu obowiązywania stawek podatku"
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), json.dumps({"count": 0, "items": []}))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(
        raport, zrodla, frazy=[sprawdz_przepisy.FrazaTytulow(fraza, "test", frozenset({"DU/2026/1288"}))]
    )
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "pusta odpowiedź wyszukiwarki" in raport.ostrzezenia[0]
    assert not any("nie zwróciła pozycji" in wpis for wpis in raport.sprawdzone)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_okno_pomija_akt_sprzed_okna_a_zostawia_z_okna_i_bez_daty() -> None:
    """Akt ogłoszony przed `od` nie jest nowy. Z okna i bez daty ogłoszenia zostają, bo nie da się udowodnić, że są stare."""
    fraza = "minimalnego wynagrodzenia"
    pozycje = [
        {"ELI": "DU/2099/1", "displayAddress": "Dz.U. 2099 poz. 1", "promulgation": "2026-11-27"},
        {"ELI": "DU/2099/2", "displayAddress": "Dz.U. 2099 poz. 2", "promulgation": "2026-12-01"},
        {"ELI": "DU/2099/3", "displayAddress": "Dz.U. 2099 poz. 3"},
    ]
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), json.dumps({"count": len(pozycje), "items": pozycje}))
    for pozycja in pozycje:
        zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(pozycja["ELI"]), json.dumps({"references": {}}))
    frazy = [sprawdz_przepisy.FrazaTytulow(fraza, "test", frozenset())]

    z_oknem = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(z_oknem, zrodla, frazy=frazy, od=OD)
    assert [z.tytul.rsplit("(", 1)[1] for z in z_oknem.zmiany] == ["DU/2099/2)", "DU/2099/3)"]
    assert z_oknem.ostrzezenia == []

    bez_okna = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(bez_okna, zrodla, frazy=frazy)
    assert len(bez_okna.zmiany) == 3


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_licznik_niezgodny_z_lista_daje_ostrzezenie() -> None:
    """Licznik 3 przy dwóch pozycjach (albo bez pola count) to odpowiedź z błędem: ostrzeżenie i brak zgłoszeń."""
    fraza = "kwoty ograniczenia rocznej podstawy wymiaru składek"
    pozycja = {"ELI": "DU/2099/1", "displayAddress": "Dz.U. 2099 poz. 1"}
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), json.dumps({"count": 3, "items": [pozycja, pozycja]}).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=[sprawdz_przepisy.FrazaTytulow(fraza, "test", frozenset())])
    assert len(raport.ostrzezenia) == 1 and "nie zgadza się z listą" in raport.ostrzezenia[0]
    assert raport.zmiany == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_wpis_obwieszczenia_o_tekscie_jednolitym_odrzucony() -> None:
    wpis = {
        "tytul": "Obwieszczenie Marszałka Sejmu Rzeczypospolitej Polskiej z dnia 7 stycznia 2026 r. w sprawie ogłoszenia jednolitego tekstu ustawy o CEIDG",
        "ma_tekst_jednolity": True,
    }
    assert not _akt_nie_jest_obwieszczeniem(wpis)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_zmieniajacy_ewidencje_ryczaltu_daje_nazwe_aktu() -> None:
    """Akt bez kluczy w rejestrze: zgłoszenie niesie nazwę aktu i wskazuje `podatki gotowosc`."""
    pozycja = {
        "ELI": "DU/2026/1700",
        "displayAddress": "Dz.U. 2026 poz. 1700",
        "status": "obowiązujący",
        "type": "Rozporządzenie",
        "title": "Rozporządzenie zmieniające rozporządzenie w sprawie ewidencji przychodów w ryczałcie",
        "references": {"Akty zmienione": [{"id": "DU/2025/1294", "date": "2026-12-10"}]},
    }
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps({"count": 1, "items": [pozycja], "totalCount": 1}).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: rozporządzenie o prowadzeniu ewidencji przychodów w ryczałcie, zmiana Dz.U. 2026 poz. 1700"
    ]
    tresc = raport.zmiany[0].tresc
    assert "rozporządzenie o prowadzeniu ewidencji przychodów w ryczałcie" in tresc
    assert "klucze nieprzypisane, sprawdź `podatki gotowosc`" in tresc
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_skrypt_help_w_izolowanym_pythonie_bez_site() -> None:
    """Workflow nie instaluje pakietu: skrypt działa z `-I -S` z samą biblioteką standardową i `src/`."""
    wynik = subprocess.run(
        [sys.executable, "-I", "-S", str(SCIEZKA_SCRIPTS / "sprawdz_przepisy.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert wynik.returncode == 0, wynik.stderr
    assert "--zglos" in wynik.stdout


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_wytnij_ust1_art22p_z_tekstu_przed_nowelizacja() -> None:
    """Ustęp 1 w t.j. Dz.U. 2026 poz. 592: trzy punkty, a ustęp 2 i dalej nie wchodzą."""
    ustep = sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), ART_22P)
    assert ustep is not None
    assert ustep.startswith("1. Podatnicy prowadzący pozarolniczą działalność gospodarczą")
    assert "3) pomimo zawarcia na fakturze" in ustep
    assert ustep.endswith("określonego w art. 108a ust. 1a tej ustawy.")
    assert "2. W przypadku" not in ustep


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_wytnij_ust1_art22p_z_tekstu_po_nowelizacji() -> None:
    """Ustęp 1 po DU/2026/1371 ma jeden punkt: płatność bez rachunku, bez wyliczenia z tekstu przed."""
    ustep = sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-ust1-po-DU2026-1371.txt"), ART_22P)
    assert ustep is not None
    assert ustep.endswith("została dokonana bez pośrednictwa rachunku płatniczego.")
    assert "lub 2)" not in ustep
    assert ustep != sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), ART_22P)


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_brzmienie_skladane_z_wierszy_i_przypisow_jest_stale() -> None:
    """Podział wiersza, dzielony wyraz i przypis doklejony do numeru ustępu nie zmieniają tekstu."""
    z_podzialem = "Art. 113. 1.29) Zwalnia się od podatku sprzedaż\ndokonywaną przez podatnika, z „przedsię-\nbiorstwa”.\n2. Drugi ustęp.\n"
    ustep = sprawdz_przepisy.wytnij_jednostke(z_podzialem, "art. 113 ust. 1")
    assert ustep == "1. Zwalnia się od podatku sprzedaż\ndokonywaną przez podatnika, z „przedsiębiorstwa”."


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_jednostka_bez_jednoznacznego_wyciecia_to_none() -> None:
    """Brak ustępu, brak artykułu, dwa nagłówki tego samego artykułu i zapis paragrafowy: czujka nie zgaduje."""
    tekst = "Art. 5.\n1. A.\nArt. 5.\n1. B.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "art. 5 ust. 1") is None
    assert sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), "art. 22p ust. 9") is None
    assert sprawdz_przepisy.wytnij_jednostke("Art. 1.\n1. A.\n", "art. 2 ust. 1") is None
    assert sprawdz_przepisy.wytnij_jednostke("§ 1. A.\n§ 1. B.\n", "§ 1") is None
    assert sprawdz_przepisy.wytnij_jednostke("Art. 81.\n§ 1. A.\n", "art. 81 § 2") is None


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_artykul_bez_ustepu_to_caly_artykul() -> None:
    tekst = "Art. 81.\n1. A.\n2. B.\nArt. 82.\n1. C.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "art. 81") == "Art. 81.\n1. A.\n2. B."


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_paragraf_2b_art81_ordynacji_to_sam_paragraf() -> None:
    """Art. 81 § 2b (Dz.U. 2026 poz. 622) to jedno zdanie; §2a i §3 sąsiednie nie wchodzą, a cały artykuł to co innego."""
    paragraf = sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 2b")
    assert paragraf == (
        "§ 2b. Korektę deklaracji, z której wynika nadpłata w wysokości większej niż 10 000 zł, "
        "składa się wraz z pisemnym uzasadnieniem przyczyn korekty."
    )
    assert paragraf != sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81")


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_paragraf_art81_nie_wchodzi_w_sasiednie_paragrafy() -> None:
    """Paragraf 1 kończy się przed § 1a, a § 2 ma tylko własne zdanie, bez § 2a."""
    par_1 = sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 1")
    assert par_1 is not None and par_1.startswith("§ 1. Jeżeli odrębne przepisy")
    assert "Osoba, która" not in par_1
    assert sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 2") == (
        "§ 2. Skorygowanie deklaracji następuje przez złożenie korygującej deklaracji."
    )


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_paragraf_bez_artykulu_i_z_ustepem_rozporzadzenia() -> None:
    """Rozporządzenie bez artykułów: § 6 ma dwa ustępy, § 7 jest następny; rachunek ręczny po tekście."""
    tekst = "§ 6. 1. Pierwszy ustęp.\n2. Drugi\nustęp.\n§ 7. Siódmy.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6 ust. 2") == "2. Drugi\nustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6 ust. 1") == "1. Pierwszy ustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6") == "§ 6. 1. Pierwszy ustęp.\n2. Drugi\nustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 7") == "§ 7. Siódmy."


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_paragraf_rozporzadzenia_2027_minimalne_wynagrodzenie() -> None:
    """Dz.U. 2026 poz. 1213 (tekst) ma §1 bez artykułów: jedna linia, wycięta w całości."""
    tekst = (
        "§ 1. Od dnia 1 stycznia 2027 r. ustala się minimalne wynagrodzenie za pracę w wysokości 4950 zł.\n"
        "§ 2. Od dnia 1 stycznia 2027 r. ustala się minimalną stawkę godzinową w wysokości 32,30 zł.\n"
        "§ 3. Rozporządzenie wchodzi w życie z dniem 1 stycznia 2027 r.\n"
    )
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 1") == (
        "§ 1. Od dnia 1 stycznia 2027 r. ustala się minimalne wynagrodzenie za pracę w wysokości 4950 zł."
    )


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_ustep_1a_art113_w_nawiasie_ostrym_jest_wycinany() -> None:
    """Ust. 1a art. 113 ustawy o VAT stoi w t.j. Dz.U. 2026 poz. 1263 w nawiasie ostrym (przepis od 1.01.2027).

    Ust. 1 kończy się przed nim, a ust. 1a ma własny skrót.
    """
    tekst = _zloty_tekst("art113-ust1-1a-fragment.txt")
    ust_1 = sprawdz_przepisy.wytnij_jednostke(tekst, "art. 113 ust. 1")
    assert ust_1 is not None and ust_1.endswith("kwoty 240 000 zł.")
    assert "wlicza się również" not in ust_1
    ust_1a = sprawdz_przepisy.wytnij_jednostke(tekst, "art. 113 ust. 1a")
    assert ust_1a is not None
    assert ust_1a.startswith("<1a. Do wartości sprzedaży, o której mowa w ust. 1, wlicza się również")
    assert "[margines: Dodany ust. 1a w art. 113" in ust_1a
    assert "2. Do wartości" not in ust_1a


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_brak_zapisanego_skrotu_idzie_do_recznego_sprawdzenia(rejestr_22p: None, katalog: Path) -> None:
    """Jednostka bez zapisanego brzmienia idzie do ręcznego sprawdzenia. `katalog` ma pusty `jednostki/`,
    bo prawdziwe dane mają już brzmienie art. 22p ust. 1 PIT i wtedy doszłoby do porównania."""
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(_tj_pozycja()), od=OD,
        czytaj=lambda eli: _zloty_tekst("art22p-przed-DU2026-1371.txt"),
    )
    assert "brak zapisanego brzmienia" in raport.zmiany[0].tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_pdftotext_brak_programu_to_blad_zrodla(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sprawdz_przepisy.shutil, "which", lambda nazwa: None)
    with pytest.raises(_czujka.BladZrodla, match="pdftotext"):
        sprawdz_przepisy.tekst_pdf(b"%PDF-1.4")


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_zgloszenie_zmiany_ustawy_o_swiadczeniach_wymienia_klucz_skladki_minimalnej() -> None:
    """Zmiana DU/2004/2135 wymienia klucz minimalnej podstawy składki zdrowotnej (art. 81), bo jest w `podstawy` reguł."""
    assert "`podstawa_minimalna_skladki_zdrowotnej` (art. 81)" in sprawdz_przepisy.klucze_aktu("DU/2004/2135")
    pozycja = _pozycja_zmiany("DU/2026/1300", {"Akty zmienione": [{"id": "DU/2004/2135", "date": "2026-12-01"}]})
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, _zmiana_w_oknie(pozycja), od=OD, czytaj=lambda eli: "")
    assert len(raport.zmiany) == 1
    assert "`podstawa_minimalna_skladki_zdrowotnej` (art. 81)" in raport.zmiany[0].tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_nowy_tekst_jednolity_daje_zgloszenie_z_eli_datami_i_kluczami(rejestr_22p: None) -> None:
    """Nowy t.j. niesie swój ELI, datę ogłoszenia i wejścia w życie oraz klucze rejestru z datą aktu bazowego."""
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset())
    pozycja = {**_tj_pozycja(), "displayAddress": "Dz.U. 2026 poz. 592", "promulgation": "2026-12-01", "entryIntoForce": "2026-12-01"}
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, nowy tekst jednolity Dz.U. 2026 poz. 592"
    ]
    tresc = raport.zmiany[0].tresc
    assert f"Adres: Dz.U. 2026 poz. 592 ({TJ_FIKCYJNY})" in tresc
    assert "Ogłoszenie tego aktu: 2026-12-01. Wejście w życie tego aktu: 2026-12-01." in tresc
    assert "akt z dnia 1991-07-26, w życiu od 1992-01-01: ogłasza tekst jednolity, data odnośnika 2026-12-01" in tresc
    assert f"`pit_koszty_bez_rachunku` ({ART_22P})" in tresc
    assert "API nie podaje zmienionych jednostek, więc sprawdź wszystkie wymienione" in tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_nowelizacja_niesie_wejscie_w_zycie_zmiany_a_nie_aktu_bazowego(rejestr_22p: None) -> None:
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset())
    pozycja = {
        **_pozycja_zmiany("DU/2026/1800", {"Akty zmienione": [{"id": ELI_PIT, "date": "2027-03-01"}]}),
        "displayAddress": "Dz.U. 2026 poz. 1800",
        "entryIntoForce": "2027-03-01",
        "promulgation": "2026-12-10",
    }
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, zmiana Dz.U. 2026 poz. 1800, wejście w życie 2027-03-01"
    ]
    assert "1992" not in raport.zmiany[0].tytul
    assert "akt z dnia 1991-07-26, w życiu od 1992-01-01: zmienia, data odnośnika 2027-03-01" in raport.zmiany[0].tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_wykonawczy_daje_zgloszenie_nowy_akt_wykonawczy(rejestr_22p: None) -> None:
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset())
    pozycja = {
        **_pozycja_zmiany("DU/2026/1695", {"Podstawa prawna": [{"id": ELI_PIT}]}),
        "displayAddress": "Dz.U. 2026 poz. 1695",
        "entryIntoForce": "2026-12-16",
    }
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, nowy akt wykonawczy Dz.U. 2026 poz. 1695, wejście w życie 2026-12-16"
    ]
    assert "wydany na podstawie; klucze:" in raport.zmiany[0].tresc


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_zapamietany_odnosnik_nie_daje_zgloszenia() -> None:
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))
    pozycja = _pozycja_zmiany("DU/2026/1800", {"Akty zmienione": [{"id": ELI_PIT, "date": "2027-03-01"}]})
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


@pytest.mark.usefixtures("pamiec_z_zasiewu")
def test_akt_bez_wpisu_w_pamieci_to_ostrzezenie() -> None:
    pamiec = _pamiec_pusta()
    del pamiec[ELI_PIT]
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, FikcyjneZrodla(), od=OD, zapamietane=pamiec)
    assert any(f"brak zapamiętanych odnośników {ELI_PIT}" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


def _pliki_katalogu(katalog: Path) -> dict[str, bytes]:
    """Zawartość wszystkich plików pod katalogiem, po ścieżce względnej; katalogi pomijane."""
    return {p.relative_to(katalog).as_posix(): p.read_bytes() for p in sorted(katalog.rglob("*")) if p.is_file()}


def test_czujka_danych_niczego_nie_zapisuje(katalog: Path) -> None:
    _zapisz_dane(
        katalog,
        "pit.toml",
        _dane_faktu("pit.testowa_stawka", "art. 30c ust. 1", _wersja_z_koncem("2026-12-31", "nastepna_wartosc")),
    )
    przed = _pliki_katalogu(katalog)
    zgloszenia = sprawdz_przepisy.zgloszenia_danych(date(2026, 12, 1), katalog)
    assert len(zgloszenia) == 1
    assert _pliki_katalogu(katalog) == przed


def test_akty_toml_z_repo_czyta_sie_i_ma_skrot_kazdego_aktu() -> None:
    """Prawdziwy `akty.toml` czyta się bez wyjątku: czujka nazywa każdy akt skrótem w tytule zgłoszenia."""
    akty = sprawdz_przepisy.wczytaj_akty()
    assert akty
    assert all(skrot.strip() for skrot in akty.values())


_ZMIANA_Z_MARGINESEM = "[1. Stare brzmienie.]\n<1. Nowe brzmienie.>\n[margines: Nowe brzmienie wchodzi w życie z dn. 1.07.2026 r.]"
_BEZ_TRESCI_PO_ZMIANIE = "[1. Stare brzmienie.]\n[margines: Uchylenie wchodzi w życie z dn. 1.07.2026 r.]"


def test_czesc_na_dzien_przed_i_po_dacie_zmiany() -> None:
    assert sprawdz_przepisy._czesc_na_dzien(_ZMIANA_Z_MARGINESEM, date(2026, 6, 30)) == (
        "1. Stare brzmienie.",
        "1. Stare brzmienie.",
        date(2026, 7, 1),
    )
    assert sprawdz_przepisy._czesc_na_dzien(_ZMIANA_Z_MARGINESEM, date(2026, 7, 1))[0] == "1. Nowe brzmienie."


def test_czesc_na_dzien_bez_znacznikow_to_caly_tekst() -> None:
    assert sprawdz_przepisy._czesc_na_dzien("1. Tekst bez zmian.", date(2027, 1, 1)) == (
        "1. Tekst bez zmian.",
        "1. Tekst bez zmian.",
        None,
    )


def test_czesc_na_dzien_po_zmianie_bez_tresci_jest_pusta() -> None:
    assert sprawdz_przepisy._czesc_na_dzien(_BEZ_TRESCI_PO_ZMIANIE, date(2027, 1, 1)) == (
        "",
        "1. Stare brzmienie.",
        date(2026, 7, 1),
    )


def test_czesc_na_dzien_dwie_daty_w_marginesach_idzie_do_recznego() -> None:
    tekst = (
        "[1. A.]\n<1. B.>\n[margines: wchodzi w życie z dn. 1.07.2026 r.]\n[margines: wchodzi w życie z dn. 1.08.2026 r.]"
    )
    assert sprawdz_przepisy._czesc_na_dzien(tekst, date(2027, 1, 1)) is None


def _zapisane_stare() -> dict[str, dict[str, sprawdz_przepisy.ZapisaneBrzmienie]]:
    return {
        ELI_PIT: {
            "art. 2 ust. 1": sprawdz_przepisy.ZapisaneBrzmienie(
                "DU/2026/592", "1. Stare brzmienie.", sprawdz_przepisy.sha256_tekstu("1. Stare brzmienie.")
            )
        }
    }


def _porownaj_jednostke(
    monkeypatch: pytest.MonkeyPatch,
    tekst: str,
    dzien: date,
    raport: _czujka.Raport,
    zapisane: dict[str, dict[str, sprawdz_przepisy.ZapisaneBrzmienie]] | None = None,
) -> list[str]:
    monkeypatch.setattr(sprawdz_przepisy, "jednostki_aktu", lambda eli, katalog=None: ["art. 2 ust. 1"])
    monkeypatch.setattr(sprawdz_przepisy, "wytnij_jednostke", lambda tekst_aktu, jednostka: tekst_aktu)
    return sprawdz_przepisy.jednostki_zmiany(
        {"ELI": "DU/2026/9001"},
        [(ELI_PIT, "Tekst jednolity dla aktu", None)],
        {ELI_PIT: "ustawa o PIT"},
        lambda eli: tekst,
        raport,
        _zapisane_stare() if zapisane is None else zapisane,
        dzien,
    )


def test_zmiana_brzmienia_porownuje_czesc_obowiazujaca_w_dniu_sprawdzenia(monkeypatch: pytest.MonkeyPatch) -> None:
    raport = _czujka.Raport()
    assert _porownaj_jednostke(monkeypatch, _ZMIANA_Z_MARGINESEM, date(2026, 6, 30), raport) == []
    assert any("bez zmiany" in wpis for wpis in raport.sprawdzone)
    wiersze = _porownaj_jednostke(monkeypatch, _ZMIANA_Z_MARGINESEM, date(2027, 1, 1), _czujka.Raport())
    assert len(wiersze) == 1
    assert "ZMIANA BRZMIENIA" in wiersze[0]
    assert "zapisane: 1. Stare brzmienie." in wiersze[0]
    assert "nowe: 1. Nowe brzmienie." in wiersze[0]


def test_po_zmianie_bez_tresci_jednostki_wiersz_do_recznego_sprawdzenia(monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze = _porownaj_jednostke(monkeypatch, _BEZ_TRESCI_PO_ZMIANIE, date(2027, 1, 1), _czujka.Raport())
    assert len(wiersze) == 1
    assert "nie ma treści tej jednostki" in wiersze[0]
    assert "dotyczy okresu przed zmianą" in wiersze[0]
    assert "ZMIANA BRZMIENIA" not in wiersze[0]


def test_porownanie_brzmienia_nie_widzi_roznicy_miedzy_myslnikami() -> None:
    """Ten sam przepis w dwóch wydaniach różni się tylko znakiem myślnika w zakresie, więc to nie zmiana."""
    assert sprawdz_przepisy._do_porownania("nr 1—3 do") == sprawdz_przepisy._do_porownania("nr 1–3 do")
    assert sprawdz_przepisy._do_porownania("nr 1—3 do") != sprawdz_przepisy._do_porownania("nr 1–4 do")


def test_porownanie_brzmienia_nie_widzi_lamania_wiersza_w_zdaniu() -> None:
    """Łamanie wiersza z PDF w środku zdania nie jest zmianą przepisu, bo zapis trzyma tekst w jednej linii."""
    assert sprawdz_przepisy._do_porownania("nieprowadzących\ndziałalności") == sprawdz_przepisy._do_porownania(
        "nieprowadzących działalności"
    )


def test_porownanie_brzmienia_pomija_naglowek_paragrafu() -> None:
    """Zapis niektórych wersji trzyma nagłówek `§ N.`, wycięcie zawsze go ma; to nie jest zmiana treści."""
    assert sprawdz_przepisy._do_porownania("§ 1. Jeżeli coś.") == sprawdz_przepisy._do_porownania("Jeżeli coś.")


def _zapisane_z(tresc: str) -> dict[str, dict[str, sprawdz_przepisy.ZapisaneBrzmienie]]:
    return {
        ELI_PIT: {
            "art. 2 ust. 1": sprawdz_przepisy.ZapisaneBrzmienie("DU/2026/592", tresc, sprawdz_przepisy.sha256_tekstu(tresc))
        }
    }


def test_okres_zapisanego_brzmienia_wobec_zmiany_rozroznia_wiersz(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapisane brzmienie z okresu przed zmianą i inne brzmienie dostają różne opisy okresu, a oba idą do ręcznego sprawdzenia."""
    przed = _porownaj_jednostke(
        monkeypatch, _BEZ_TRESCI_PO_ZMIANIE, date(2027, 1, 1), _czujka.Raport(), _zapisane_z("1. Stare brzmienie.")
    )
    inny = _porownaj_jednostke(
        monkeypatch, _BEZ_TRESCI_PO_ZMIANIE, date(2027, 1, 1), _czujka.Raport(), _zapisane_z("1. Jeszcze inne brzmienie.")
    )
    assert len(przed) == 1 and "dotyczy okresu przed zmianą" in przed[0]
    assert len(inny) == 1 and "dotyczy okresu inny niż przed zmianą" in inny[0]


def test_tekst_jednolity_z_nowelizacja_po_nie_jest_czytany(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tekst jednolity, po którym wydano nowelizację, nie daje tekstu do porównania: wszystkie jednostki idzą jednym wierszem."""
    monkeypatch.setattr(sprawdz_przepisy, "jednostki_aktu", lambda eli, katalog=None: ["art. 2 ust. 1"])

    def nie_czytaj(eli: str) -> str:
        raise AssertionError("tekst z nowelizacją po nim nie jest czytany")

    raport = _czujka.Raport()
    wiersze = sprawdz_przepisy.jednostki_zmiany(
        _tj_pozycja(nowelizacje_po=["DU/2026/1300"]),
        [(ELI_PIT, sprawdz_przepisy.TEKST_JEDNOLITY, None)],
        {ELI_PIT: "ustawa o PIT"},
        nie_czytaj,
        raport,
        _zapisane_stare(),
        DZIEN_BIEGU,
    )
    assert len(wiersze) == 1
    assert "tekst jednolity ma nowelizacje po sobie (DU/2026/1300)" in wiersze[0]
    assert raport.sprawdzone == [] and raport.ostrzezenia == []


def test_nieodczytany_tekst_jednolity_daje_wiersz_i_ostrzezenie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sprawdz_przepisy, "jednostki_aktu", lambda eli, katalog=None: ["art. 2 ust. 1"])

    def czytaj(eli: str) -> str:
        raise _czujka.BladZrodla("brak odpowiedzi")

    raport = _czujka.Raport()
    wiersze = sprawdz_przepisy.jednostki_zmiany(
        _pozycja_tj(),
        [(ELI_PIT, sprawdz_przepisy.TEKST_JEDNOLITY, None)],
        {ELI_PIT: "ustawa o PIT"},
        czytaj,
        raport,
        _zapisane_stare(),
        DZIEN_BIEGU,
    )
    assert len(wiersze) == 1 and "nie odczytano tekstu DU/2026/592" in wiersze[0]
    assert raport.ostrzezenia == ["nie odczytano tekstu DU/2026/592: brak odpowiedzi"]


def test_czujka_nie_przyjmuje_zmienionego_brzmienia(katalog: Path) -> None:
    """Zmiana brzmienia idzie do wiersza do sprawdzenia, a zapisany plik brzmienia zostaje bez zmian."""
    _zapisz_brzmienie(katalog, "DU-1991-350", "pkt 1", "Podatek wynosi 19 procent dochodu.", ELI_TJ_PIT)
    plik = katalog / "przepisy" / "jednostki" / "DU-1991-350.toml"
    przed = plik.read_bytes()
    wiersze, _raport = _porownaj_tj(katalog, "Podatek wynosi 20 procent dochodu.1)")
    assert len(wiersze) == 1
    assert "ZMIANA BRZMIENIA" in wiersze[0]
    assert plik.read_bytes() == przed
