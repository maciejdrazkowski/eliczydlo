"""Testy czujki przepisów (`scripts/sprawdz_przepisy.py`) na złotych próbkach u źródeł.

Próbki w `dane/czujka_przepisy/` to rzeczywiste odpowiedzi API ELI Sejmu,
kanałów RSS i wydań CIRFMF/ksef-api (dane publiczne urzędowe, bez danych
osobowych). Zmiany ELI są zapisane w dwóch stronach odpowiedzi: pełna
pierwsza strona i resztka; przy aktach dotykających aktów bazowych zostały
pola czytane przez skrypt, przy pozostałych tylko identyfikator i status.
Każdy test podstawia własny pobieracz (słownik adres -> bajty), więc nic nie
wychodzi do sieci. Liczby w asercjach policzone z treści próbek: obie strony
zmian ELI mają 205 pozycji, z których 14 dotyka aktów bazowych (siedem
tekstów jednolitych aktów bazowych i siedem nowelizacji z datą wejścia w
życie w oknie, w tym dwie z resztki na drugiej stronie); próbka GUS ma 4
pozycje pasujące do fraz, wszystkie sprzed okna; wydania KSeF mają jedno
wydanie w oknie i dwa starsze opublikowane.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
#: `scripts/` nie jest pakietem; skrypt importuje `_czujka` po ścieżce, więc test
#: kładzie ten katalog na `sys.path` i ładuje oba moduły z tej samej kopii.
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

KATALOG_DANYCH = Path(__file__).resolve().parent / "dane" / "czujka_przepisy"
#: Okno delty w testach: `since` otwiera okno, w którym próbki mają swoje
#: wpisy — nowe nowelizacje, wydanie KSeF i nic z pozycji starszych.
OD = "2026-11-28T00:00:00"
#: Data pozycji fikcyjnego kanału RSS: wewnątrz okna, żeby filtr dat jej nie zajął.
DATA_W_OKNIE = "Mon, 30 Nov 2026 14:52:00 +0100"
#: Dzień biegu w testach pełnych: 15.06.2026 nie ma braków w rejestrze reguł ani w tabeli
#: przeciętnego wynagrodzenia, więc wynik nie zależy od daty uruchomienia testu.
DZIEN_BIEGU = date(2026, 6, 15)
#: Próbki pierwszych stron wyszukiwania fraz (odpowiedzi API ELI z 15.12.2026), z frazą.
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
    ("stawek podatku od towarów i usług", "eli-search-title-stawki-vat.json"),
    ("zwolnienia z obowiązku prowadzenia przy użyciu programów komputerowych", "eli-search-title-zwolnienia-jpk.json"),
    ("w sprawie przeciętnego wynagrodzenia w", "eli-search-title-przecietne-kwartalne-pfron.json"),
    ("przeciętnego wynagrodzenia miesięcznego w gospodarce narodowej", "eli-search-title-przecietne-gospodarka-narodowa.json"),
)


def _zloty(nazwa: str) -> bytes:
    return (KATALOG_DANYCH / nazwa).read_bytes()


def _zloty_json(nazwa: str) -> dict:
    return json.loads(_zloty(nazwa))


class FikcyjneZrodla:
    """Pobieracz z gotowymi odpowiedziami; adres bez odpowiedzi to błąd sieci."""

    def __init__(self) -> None:
        self.odpowiedzi: dict[str, bytes] = {}
        self.odebrane: list[str] = []
        self.naglowki: list[dict[str, str] | None] = []

    def dodaj(self, adres: str, zawartosc: bytes | str) -> None:
        self.odpowiedzi[adres] = zawartosc if isinstance(zawartosc, bytes) else zawartosc.encode()

    def bez(self, adres: str) -> None:
        self.odpowiedzi.pop(adres, None)

    def __call__(self, adres: str, naglowki: dict[str, str] | None = None) -> bytes:
        self.odebrane.append(adres)
        self.naglowki.append(naglowki)
        if adres not in self.odpowiedzi:
            raise _czujka.BladZrodla(f"nie udało się pobrać {adres}: brak odpowiedzi")
        return self.odpowiedzi[adres]


class FikcyjnyGh:
    def __init__(self, otwarte: list[str], kod_tworzenia: int = 0) -> None:
        self.otwarte = otwarte
        self.kod_tworzenia = kod_tworzenia
        self.wywolania: list[tuple[str, ...]] = []

    def __call__(self, *argumenty: str) -> subprocess.CompletedProcess[str]:
        self.wywolania.append(argumenty)
        if argumenty[1] == "list":
            return subprocess.CompletedProcess(argumenty, 0, json.dumps([{"number": i + 1, "title": t} for i, t in enumerate(self.otwarte)]), "")
        assert argumenty[1] == "create"
        return subprocess.CompletedProcess(argumenty, self.kod_tworzenia, "", "gh: błąd fikcyjny" if self.kod_tworzenia else "")


def kanal_rss(*tytuly: str) -> bytes:
    pozycje = "".join(
        f"<item><title>{tytul}</title><pubDate>{DATA_W_OKNIE}</pubDate></item>" for tytul in tytuly
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Fikcyjny</title>{pozycje}</channel></rss>'.encode()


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


def _pamiec_pusta() -> dict:
    """Pamięć odnośników bez zapamiętanych pozycji: każdy odnośnik aktu bazowego jest nowy."""
    return {eli: sprawdz_przepisy.StanAktu(None, None, frozenset()) for eli in sprawdz_przepisy.AKTY_BAZOWE}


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


@pytest.fixture(autouse=True)
def pamiec_odnosnikow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plik = tmp_path / "przepisy_odnosniki.json"
    sprawdz_przepisy.zapisz_odnosniki(_pamiec_jak_w_rejestrze(), plik)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)


@pytest.fixture
def bez_tokenu(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield


# --- Zmiany ELI: strony, deduplikacja, okno dotknięć (dane z obu stron próbki) ---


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
    assert raport.sprawdzone[-1] == f"zmiany ELI od {OD}: 205 zmian, 7 dotyka aktów bazowych"


def test_niedostepna_druga_strona_ostrzezenie_a_pierwsza_dzieje() -> None:
    zrodla = zrodla_zmian_eli()
    zrodla.bez(sprawdz_przepisy.adres_zmian(OD, offset=200))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "wczytano 200 zmian" in raport.ostrzezenia[0]
    # Zgłoszenia z pierwszej strony zostają; z resztki nie ma nikogo.
    assert len(raport.zmiany) == 5
    assert all("(DU/2026/1605)" not in z.tresc and "(DU/2026/1609)" not in z.tresc for z in raport.zmiany)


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


def test_niedostepny_rejestr_zmian_daje_ostrzezenie() -> None:
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, FikcyjneZrodla(), od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "pominięto zmiany ELI" in raport.ostrzezenia[0]


def test_zmiany_w_zlym_jsonie_daja_ostrzezenie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), b"to nie jest json")
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie jest dokumentem JSON" in raport.ostrzezenia[0]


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


def test_metadane_aktu_bazowego_bez_nowego_odnosnika_nie_daja_zgloszenia() -> None:
    """Metadane samego aktu bazowego (w próbce zmienione 2026-12-03) bez nowego odnośnika to wpis w logu."""
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any("(DU/1991/350)" in z.tresc for z in raport.zmiany)
    assert any("metadane aktu bazowego DU/1991/350 w rejestrze zmian" in s and "bez zgłoszenia z tej pozycji" in s for s in raport.sprawdzone)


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


# --- Tytuły ELI (dane z próbek wyszukiwania) ---


def _frazy(fraza: str) -> list:
    return [f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == fraza]


def _pozycja_fikcyjna(plik: str, eli: str) -> bytes:
    """Prawdziwa próbka wyszukiwania z pierwszą pozycją przepisaną na identyfikator spoza `znane`.

    Reszta odpowiedzi zostaje, więc podstawa prawna i data wejścia w życie pochodzą z próbki."""
    dane = _zloty_json(plik)
    dane["items"][0] = {**dane["items"][0], "ELI": eli, "displayAddress": "Dz.U. 2099 poz. 1"}
    return json.dumps(dane).encode()


def _szczegoly_fikcyjne(plik: str, eli: str) -> bytes:
    return json.dumps({"ELI": eli, "references": _zloty_json(plik)["items"][0]["references"]}).encode()


def test_obwieszczenie_zdrowotne_z_probki_bez_zgloszen() -> None:
    """Pierwsza strona frazy z 15.12.2026 jest w `znane`, więc próbka nie daje zgłoszenia."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("kwoty składki na ubezpieczenie zdrowotne"))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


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


def test_rozporzadzenie_min_wyn_z_probki_bez_zgloszen() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _zloty("eli-search-title-min-wyn.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("minimalnego wynagrodzenia"))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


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


def test_odsetki_bez_falszywych_trafien() -> None:
    """Pierwsza strona frazy o 172 pozycjach: wszystkie akty są już znane."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("odsetek za zwłokę"), _zloty("eli-search-title-odsetki.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == "odsetek za zwłokę"])
    assert raport.zmiany == []
    assert len(raport.sprawdzone) == 1 and "bez nowych aktów (5 pozycji)" in raport.sprawdzone[0]
    assert raport.ostrzezenia == []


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


def test_niedostepne_szczegoly_ostrzezenie_a_zgloszenie_zostaje() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _pozycja_fikcyjna("eli-search-title-obw-zdrowotna.json", "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy("kwoty składki na ubezpieczenie zdrowotne"))
    assert len(raport.zmiany) == 1
    assert len(raport.ostrzezenia) == 1 and "szczegóły DU/2099/1 niedostępne" in raport.ostrzezenia[0]
    # Podstawa prawna z wyniku wyszukiwania ratuje treść zgłoszenia.
    assert "art. 30c ust. 2c" in raport.zmiany[0].tresc


# --- Kanały RSS: frazy i okno daty ---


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


# --- Wydania KSeF: okno publikacji ---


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


# --- Akty bazowe: pokrycie weryfikacją ELI ---


def test_eli_z_podstawy_regul_pokryte_akty_bazowe_albo_znane() -> None:
    """Każdy ELI z `podstawy` reguł jest pilnowany przez czujkę albo znany z wyszukiwania frazy.

    Pilnowany przez czujkę to akt bazowy albo odnośnik zapamiętany u aktu bazowego (ustawa zmieniająca,
    np. DU/2024/1721 przy DU/2004/535, z której pochodzi limit SME od 1.01.2025).
    """
    znane = set().union(*(fraza.znane for fraza in sprawdz_przepisy.FRAZY_TYTULOW))
    # Prawdziwy plik z repozytorium: fixture `pamiec_odnosnikow` podmienia `PLIK_ODNOSNIKOW` na pusty.
    plik = Path(sprawdz_przepisy.__file__).resolve().parent / "przepisy_odnosniki.json"
    zapamietane = json.loads(plik.read_text(encoding="utf-8"))
    odnosniki = {
        odnosnik
        for eli, stan in zapamietane.items()
        if eli in sprawdz_przepisy.AKTY_BAZOWE
        for odnosnik in stan["odnosniki"]
    }
    podstawy = {podstawa.eli for regula in sprawdz_przepisy.rr.REGULY for podstawa in regula.podstawy}
    assert "DU/1998/930" in podstawy
    assert sorted(podstawy - set(sprawdz_przepisy.AKTY_BAZOWE) - znane - odnosniki) == []


def test_akty_bazowe_pokryte_weryfikacja_z_api_eli() -> None:
    """Każdy akt bazowy z listy skryptu ma identyfikator potwierdzony z prawdziwej odpowiedzi API ELI."""
    weryfikacja = _zloty_json("eli-akty-bazowe-weryfikacja.json")
    assert set(sprawdz_przepisy.AKTY_BAZOWE) <= set(weryfikacja)


# --- Zgłoszenia i pełny bieg ---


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


def test_main_zwraca_jeden_gdy_zrodla_niedostepne(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bieg bez sprawnego źródła nie może być zielony, choć zgłoszeń też brak."""
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", FikcyjneZrodla())
    assert sprawdz_przepisy.main(["--od", OD]) == 1


def test_pelny_bieg_odpytuje_kazde_zrodlo_i_zapisuje_wynik_kazdej_kontroli() -> None:
    """Pełny bieg czyta każde źródło (ELI, frazy tytułów, trzy kanały ZUS, GUS, KSeF) i zostawia wpis
    o rejestrze reguł i certyfikacie. Liczba zgłoszeń tego nie pokaże: zera z kontroli też dają zero."""
    zrodla = zrodla_zlote()
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD, dzisiaj=DZIEN_BIEGU)
    wymagane = {
        sprawdz_przepisy.adres_zmian(OD),
        sprawdz_przepisy.ADRES_RSS_GUS,
        sprawdz_przepisy.ADRES_RELEASEY_KSEF,
        *(adres for adres, _nazwa in sprawdz_przepisy.ADRESY_RSS_ZUS),
        *(sprawdz_przepisy.adres_szukania(fraza.fraza) for fraza in sprawdz_przepisy.FRAZY_TYTULOW),
    }
    assert wymagane <= set(zrodla.odebrane)
    # Na 15.06.2026 w rejestrze nie ma braków, więc kontrola zapisuje zero zgłoszeń.
    assert "rejestr reguł na 2026-06-15: braki zgłoszone 0" in raport.sprawdzone
    assert any(wpis.startswith("certyfikat MF mf-prod.pem:") for wpis in raport.sprawdzone)


def test_pelny_bieg_zglasza_braki_rejestru_z_data_grudnia(rejestr_z_brakami: None) -> None:
    """Pełny bieg 15.12.2027 (przez `sprawdz()`, nie przez `sprawdz_brak_wartosci` osobno): trzy braki na 1.01.2028."""
    raport = sprawdz_przepisy.sprawdz(zrodla_zlote(), od=OD, dzisiaj=date(2027, 12, 15))
    braki = sorted(z.tytul for z in raport.zmiany if z.zrodlo == "Rejestr reguł programu")
    assert braki == sorted(
        [
            "Przepisy: brak fp_stawka na 2028-01-01",
            "Przepisy: brak odsetki_handlowe_stopa na 2028-01-01",
            "Przepisy: brak ryczalt_zdrowotna_przecietne_iv_kw na 2028-01-01",
        ]
    )
    assert "rejestr reguł na 2027-12-15: braki zgłoszone 3" in raport.sprawdzone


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


# --- Frazy: próbki z 15.12.2026 są znane, pozycja spoza listy daje jedno zgłoszenie ---


@pytest.mark.parametrize(("fraza", "plik"), PROBKI_FRAZ)
def test_probka_frazy_bez_zgloszen(fraza: str, plik: str) -> None:
    """Każda pozycja pierwszej strony z 15.12.2026 jest w `znane` swojej frazy."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _zloty(plik))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy(fraza))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


@pytest.mark.parametrize(("fraza", "plik"), PROBKI_FRAZ)
def test_pozycja_spoza_znane_daje_zgloszenie_w_kazdej_frazie(fraza: str, plik: str) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania(fraza), _pozycja_fikcyjna(plik, "DU/2099/1"))
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("DU/2099/1"), _szczegoly_fikcyjne(plik, "DU/2099/1"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=_frazy(fraza))
    assert len(raport.zmiany) == 1 and raport.zmiany[0].tytul.endswith("(DU/2099/1)")
    assert raport.ostrzezenia == []


# --- Akty bazowe: obwieszczenie o tekście jednolitym nie jest aktem ---


def _akt_nie_jest_obwieszczeniem(wpis: dict) -> bool:
    """Wpis weryfikacji to akt, a nie obwieszczenie o tekście jednolitym: taki wpis niesie
    tytuł „Obwieszczenie…” albo flagę `ma_tekst_jednolity`."""
    return not wpis["tytul"].startswith("Obwieszczenie") and wpis["ma_tekst_jednolity"] is False


def test_akty_bazowe_nie_sa_obwieszczeniami_o_tekscie_jednolitym() -> None:
    weryfikacja = _zloty_json("eli-akty-bazowe-weryfikacja.json")
    assert [eli for eli in sprawdz_przepisy.AKTY_BAZOWE if not _akt_nie_jest_obwieszczeniem(weryfikacja[eli])] == []


def test_wpis_obwieszczenia_o_tekscie_jednolitym_odrzucony() -> None:
    wpis = {
        "tytul": "Obwieszczenie Marszałka Sejmu Rzeczypospolitej Polskiej z dnia 7 stycznia 2026 r. w sprawie ogłoszenia jednolitego tekstu ustawy o CEIDG",
        "ma_tekst_jednolity": True,
    }
    assert not _akt_nie_jest_obwieszczeniem(wpis)


# --- Zmiana aktu bez kluczy w rejestrze ---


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


# --- Skrypt bez pakietu programu ---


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


# --- Brak wartości w rejestrze: kanarki przeniesione z testów na datach stałych ---

#: Rejestr testowy: okna roczne z końcem 31.12 (w tym przeciętne wynagrodzenie GUS), klucz bezterminowy,
#: odsetki z oknami półrocznymi.
REGULY_BRAKOW = (
    sprawdz_przepisy.rr.Regula(
        "fp_stawka", Decimal("0.0245"), date(2027, 1, 1), date(2027, 12, 31), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2025/620", "art. 1"),),
    ),
    sprawdz_przepisy.rr.Regula(
        "ryczalt_zdrowotna_przecietne_iv_kw", Decimal("9000.00"), date(2027, 1, 1), date(2027, 12, 31), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2004/2135", "art. 5 pkt 31"),),
    ),
    sprawdz_przepisy.rr.Regula(
        "fs_stawka", Decimal("0.0100"), date(2026, 1, 1), None, "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2018/2192", "art. 1"),),
    ),
    sprawdz_przepisy.rr.Regula(
        "odsetki_handlowe_stopa", Decimal("0.1175"), date(2027, 1, 1), date(2027, 6, 30), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2013/403", "art. 11c"),),
    ),
    sprawdz_przepisy.rr.Regula(
        "odsetki_handlowe_stopa", Decimal("0.1175"), date(2027, 7, 1), date(2027, 12, 31), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2013/403", "art. 11c"),),
    ),
)


@pytest.fixture
def rejestr_z_brakami(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sprawdz_przepisy.rr, "REGULY", REGULY_BRAKOW)


def _tytuly_braku(dzien: date) -> list[str]:
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_brak_wartosci(raport, dzisiaj=dzien)
    return [z.tytul for z in raport.zmiany]


def test_brak_na_nowy_rok_i_odsetki_zglaszane_z_grudnia(rejestr_z_brakami: None) -> None:
    """15.12.R: zgłoszenia na klucze z końcem 31.12.R (w tym przeciętne wynagrodzenie) i odsetki; 18.12.R ma te same tytuły."""
    trzy = {
        "Przepisy: brak fp_stawka na 2028-01-01",
        "Przepisy: brak odsetki_handlowe_stopa na 2028-01-01",
        "Przepisy: brak ryczalt_zdrowotna_przecietne_iv_kw na 2028-01-01",
    }
    assert set(_tytuly_braku(date(2027, 12, 15))) == trzy
    assert set(_tytuly_braku(date(2027, 12, 18))) == trzy


def test_brak_wartosci_nie_zglasza_w_oknach_z_pokryciem(rejestr_z_brakami: None) -> None:
    """15.10.R i 15.05.R: odsetki są na początek następnego półrocza, więc brak zgłoszeń."""
    assert _tytuly_braku(date(2027, 10, 15)) == []
    assert _tytuly_braku(date(2027, 5, 15)) == []


def test_odsetki_z_oknem_do_30_06_zglaszane_z_maja_a_nie_z_kwietnia(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopa odsetek tylko do 30.06.2027: od 1.05 czujka pyta o 1.07, więc 15.05 zgłasza brak na 1.07,
    a 30.04 jeszcze nie. Bez bloku `cel` w `sprawdz_brak_wartosci` 15.05 da pustą listę i test jest czerwony."""
    regula = sprawdz_przepisy.rr.Regula(
        "odsetki_handlowe_stopa", Decimal("0.1175"), date(2027, 1, 1), date(2027, 6, 30), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa("DU/2013/403", "art. 11c"),),
    )
    monkeypatch.setattr(sprawdz_przepisy.rr, "REGULY", (regula,))
    assert _tytuly_braku(date(2027, 4, 30)) == []
    assert _tytuly_braku(date(2027, 5, 15)) == ["Przepisy: brak odsetki_handlowe_stopa na 2027-07-01"]


def test_brak_przecietnego_wynagrodzenia_na_nowy_rok_jak_inne_klucze(rejestr_z_brakami: None) -> None:
    """2.02.R+1: kwota GUS za nowy rok jeszcze nie jest w rejestrze, więc zgłoszenie jak dla każdego klucza."""
    tytuly = _tytuly_braku(date(2028, 2, 2))
    assert "Przepisy: brak ryczalt_zdrowotna_przecietne_iv_kw na 2028-01-01" in tytuly
    assert "Przepisy: brak fp_stawka na 2028-01-01" in tytuly
    assert "Przepisy: brak odsetki_handlowe_stopa na 2028-01-01" in tytuly
    assert len(tytuly) == 3


def test_otwarte_zgloszenie_blokuje_ponowne_w_kolejnym_biegu(rejestr_z_brakami: None) -> None:
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_brak_wartosci(raport, dzisiaj=date(2028, 2, 2))
    gh = FikcyjnyGh(otwarte=["Przepisy: brak fp_stawka na 2028-01-01", "Przepisy: brak odsetki_handlowe_stopa na 2028-01-01"])
    utworzone = _czujka.zglos(raport, gh, etykieta="przepisy")
    assert utworzone == ["Przepisy: brak ryczalt_zdrowotna_przecietne_iv_kw na 2028-01-01"]


def test_brak_wartosci_nie_daje_ostrzezenia_kod_zero(rejestr_z_brakami: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Braki to zgłoszenia z kodem 0; kod 1 zostaje dla nieodczytanego źródła."""
    zrodla = zrodla_zlote()
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", zrodla)
    assert sprawdz_przepisy.main(["--od", OD]) == 0


# --- Brzmienie jednostek z podstawy ---

#: Art. 22p ust. 1 PIT: fragmenty złote z tekstu jednolitego Dz.U. 2026 poz. 592 (przed) i z
#: nowelizacji Dz.U. 2026 poz. 1371 art. 1 pkt 2 lit. a (po). Plik „po” to nagłówek
#: `Art. 22p.` plus ustęp 1 w brzmieniu z cytatu ustawy; reszta artykułu nie jest potrzebna.
ART_22P = "art. 22p ust. 1"
ELI_PIT = "DU/1991/350"
#: Pozycja fikcyjna: tekst jednolity i nowelizacja po nim to identyfikatory ELI bez prawdziwych aktów.
TJ_FIKCYJNY = "DU/2026/9999"


def _zloty_tekst(nazwa: str) -> str:
    return (KATALOG_DANYCH / nazwa).read_text(encoding="utf-8")


def _skrot_przed() -> str:
    ustep = sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), ART_22P)
    assert ustep is not None
    return sprawdz_przepisy.skrot_brzmienia(ustep)


@pytest.fixture
def rejestr_22p(monkeypatch: pytest.MonkeyPatch) -> None:
    regula = sprawdz_przepisy.rr.Regula(
        "pit_koszty_bez_rachunku", Decimal("1"), date(2026, 1, 1), date(2027, 12, 31), "test",
        podstawy=(sprawdz_przepisy.rr.Podstawa(ELI_PIT, ART_22P),),
    )
    monkeypatch.setattr(sprawdz_przepisy.rr, "REGULY", (regula,))


def _pozycja_zmiany(eli: str, referencje: dict) -> dict:
    return {
        "ELI": eli,
        "title": f"Akt {eli}",
        "displayAddress": f"Dz.U. {eli}",
        "status": "obowiązujący",
        "type": "Ustawa",
        "references": referencje,
    }


def _zmiana_w_oknie(pozycja: dict) -> FikcyjneZrodla:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps({"items": [pozycja], "totalCount": 1}))
    return zrodla


def _tj_pozycja(*, nowelizacje_po: list[str] | None = None) -> dict:
    referencje: dict = {"Tekst jednolity dla aktu": [{"id": ELI_PIT, "date": "2026-12-01"}]}
    if nowelizacje_po:
        referencje["Nowelizacje po tekście jednolitym"] = [{"id": eli} for eli in nowelizacje_po]
    return _pozycja_zmiany(TJ_FIKCYJNY, referencje)


def _klucz_22p() -> str:
    return sprawdz_przepisy.klucz_skrotu(ELI_PIT, ART_22P)


def test_wytnij_ust1_art22p_z_tekstu_przed_nowelizacja() -> None:
    """Ustęp 1 w t.j. Dz.U. 2026 poz. 592: trzy punkty, a ustęp 2 i dalej nie wchodzą."""
    ustep = sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), ART_22P)
    assert ustep is not None
    assert ustep.startswith("1. Podatnicy prowadzący pozarolniczą działalność gospodarczą")
    assert "3) pomimo zawarcia na fakturze" in ustep
    assert ustep.endswith("określonego w art. 108a ust. 1a tej ustawy.")
    assert "2. W przypadku" not in ustep


def test_wytnij_ust1_art22p_z_tekstu_po_nowelizacji() -> None:
    """Ustęp 1 po DU/2026/1371 ma jeden punkt: płatność bez rachunku, bez wyliczenia z tekstu przed."""
    ustep = sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-ust1-po-DU2026-1371.txt"), ART_22P)
    assert ustep is not None
    assert ustep.endswith("została dokonana bez pośrednictwa rachunku płatniczego.")
    assert "lub 2)" not in ustep
    assert ustep != sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), ART_22P)


def test_brzmienie_skladane_z_wierszy_i_przypisow_jest_stale() -> None:
    """Podział wiersza, dzielony wyraz i przypis doklejony do numeru ustępu nie zmieniają tekstu."""
    z_podzialem = "Art. 113. 1.29) Zwalnia się od podatku sprzedaż\ndokonywaną przez podatnika, z „przedsię-\nbiorstwa”.\n2. Drugi ustęp.\n"
    ustep = sprawdz_przepisy.wytnij_jednostke(z_podzialem, "art. 113 ust. 1")
    assert ustep == "1. Zwalnia się od podatku sprzedaż dokonywaną przez podatnika, z „przedsiębiorstwa”."


def test_jednostka_bez_jednoznacznego_wyciecia_to_none() -> None:
    """Brak ustępu, brak artykułu, dwa nagłówki tego samego artykułu i zapis paragrafowy: czujka nie zgaduje."""
    tekst = "Art. 5.\n1. A.\nArt. 5.\n1. B.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "art. 5 ust. 1") is None
    assert sprawdz_przepisy.wytnij_jednostke(_zloty_tekst("art22p-przed-DU2026-1371.txt"), "art. 22p ust. 9") is None
    assert sprawdz_przepisy.wytnij_jednostke("Art. 1.\n1. A.\n", "art. 2 ust. 1") is None
    assert sprawdz_przepisy.wytnij_jednostke("§ 1. A.\n§ 1. B.\n", "§ 1") is None
    assert sprawdz_przepisy.wytnij_jednostke("Art. 81.\n§ 1. A.\n", "art. 81 § 2") is None


def test_artykul_bez_ustepu_to_caly_artykul() -> None:
    tekst = "Art. 81.\n1. A.\n2. B.\nArt. 82.\n1. C.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "art. 81") == "1. A. 2. B."


def _ordynacja_art81() -> str:
    return _zloty_tekst("ordynacja-art81-fragment.txt")


def test_paragraf_2b_art81_ordynacji_to_sam_paragraf() -> None:
    """Art. 81 § 2b (Dz.U. 2026 poz. 622) to jedno zdanie; §2a i §3 sąsiednie nie wchodzą, a cały artykuł to co innego."""
    paragraf = sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 2b")
    assert paragraf == (
        "Korektę deklaracji, z której wynika nadpłata w wysokości większej niż 10 000 zł, "
        "składa się wraz z pisemnym uzasadnieniem przyczyn korekty."
    )
    assert paragraf != sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81")


def test_paragraf_art81_nie_wchodzi_w_sasiednie_paragrafy() -> None:
    """Paragraf 1 kończy się przed § 1a, a § 2 ma tylko własne zdanie, bez § 2a."""
    par_1 = sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 1")
    assert par_1 is not None and par_1.startswith("Jeżeli odrębne przepisy")
    assert "Osoba, która" not in par_1
    assert sprawdz_przepisy.wytnij_jednostke(_ordynacja_art81(), "art. 81 § 2") == (
        "Skorygowanie deklaracji następuje przez złożenie korygującej deklaracji."
    )


def test_paragraf_bez_artykulu_i_z_ustepem_rozporzadzenia() -> None:
    """Rozporządzenie bez artykułów: § 6 ma dwa ustępy, § 7 jest następny; rachunek ręczny po tekście."""
    tekst = "§ 6. 1. Pierwszy ustęp.\n2. Drugi\nustęp.\n§ 7. Siódmy.\n"
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6 ust. 2") == "2. Drugi ustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6 ust. 1") == "1. Pierwszy ustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 6") == "1. Pierwszy ustęp. 2. Drugi ustęp."
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 7") == "Siódmy."


def test_paragraf_rozporzadzenia_2027_minimalne_wynagrodzenie() -> None:
    """Dz.U. 2026 poz. 1213 (tekst) ma §1 bez artykułów: jedna linia, wycięta w całości."""
    tekst = (
        "§ 1. Od dnia 1 stycznia 2027 r. ustala się minimalne wynagrodzenie za pracę w wysokości 4950 zł.\n"
        "§ 2. Od dnia 1 stycznia 2027 r. ustala się minimalną stawkę godzinową w wysokości 32,30 zł.\n"
        "§ 3. Rozporządzenie wchodzi w życie z dniem 1 stycznia 2027 r.\n"
    )
    assert sprawdz_przepisy.wytnij_jednostke(tekst, "§ 1") == (
        "Od dnia 1 stycznia 2027 r. ustala się minimalne wynagrodzenie za pracę w wysokości 4950 zł."
    )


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


def test_jednostki_art113_z_rejestru_sa_w_tekscie_ustawy() -> None:
    """Rejestr cytuje art. 113 ust. 1 i ust. 1a; każda z nich musi dać się wyciąć z tekstu ustawy o VAT."""
    tekst = _zloty_tekst("art113-ust1-1a-fragment.txt")
    jednostki = {p.jednostka for r in sprawdz_przepisy.rr.REGULY for p in r.podstawy if p.eli == "DU/2004/535" and p.jednostka.startswith("art. 113 ")}
    assert {"art. 113 ust. 1", "art. 113 ust. 1a"} <= jednostki
    for jednostka in sorted(jednostki):
        assert sprawdz_przepisy.wytnij_jednostke(tekst, jednostka) is not None, jednostka


def test_nowelizacja_po_tekscie_jednolitym_idzie_do_recznego_sprawdzenia(rejestr_22p: None) -> None:
    """DU/2026/1371 zmienia art. 22p: czujka nie czyta jeszcze brzmienia, tylko prosi o ręczne sprawdzenie."""
    pozycja = _pozycja_zmiany("DU/2026/1371", {"Akty zmienione": [{"id": ELI_PIT, "date": "2026-12-01"}]})
    czytane: list[str] = []
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", (), _skrot_przed())},
        czytaj=lambda eli: czytane.append(eli) or "",
    )
    assert czytane == []
    assert len(raport.zmiany) == 1
    assert f"Jednostki: {ART_22P}" in raport.zmiany[0].tresc
    assert "do ręcznego sprawdzenia, odnośnik nie podaje tekstu jednolitego" in raport.zmiany[0].tresc


def test_tekst_jednolity_z_nowelizacjami_po_nim_idzie_do_recznego_sprawdzenia(rejestr_22p: None) -> None:
    pozycja = _tj_pozycja(nowelizacje_po=["DU/2026/1371"])
    czytane: list[str] = []
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", (), _skrot_przed())},
        czytaj=lambda eli: czytane.append(eli) or "",
    )
    assert czytane == []
    assert "tekst jednolity ma nowelizacje po sobie (DU/2026/1371)" in raport.zmiany[0].tresc


def test_akt_z_tysiacem_jednostek_daje_jeden_zbiorczy_wiersz(
    rejestr_22p: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nowelizacja aktu z 1000 jednostkami w rejestrze: jeden wiersz z liczbą, 20 pierwszymi nazwami i resztą,
    a nie tysiąc wierszy. Jednostki podstawia test, żeby nie zależeć od rejestru ani kart w repozytorium."""
    jednostki = [f"art. {n}" for n in range(1, 1001)]
    monkeypatch.setattr(sprawdz_przepisy, "pary_jednostek", lambda eli: jednostki if eli == ELI_PIT else [])
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    pozycja = _pozycja_zmiany("DU/2026/1371", {"Akty zmienione": [{"id": ELI_PIT, "date": "2026-12-01"}]})
    raport = _czujka.Raport()

    sprawdz_przepisy.sprawdz_zmiany_eli(raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "")

    tresc = raport.zmiany[0].tresc
    nazwa = sprawdz_przepisy.AKTY_BAZOWE[ELI_PIT].nazwa
    wiersz = (
        f"- 1000 jednostek w {nazwa} (`{ELI_PIT}`): do ręcznego sprawdzenia, odnośnik nie podaje tekstu jednolitego. "
        f"Jednostki: {', '.join(jednostki[:20])} i jeszcze 980, pełna lista w logu biegu"
    )
    assert wiersz in tresc.splitlines()
    assert tresc.count("jednostek w ") == 1
    assert len(tresc) < 60_000
    assert ", ".join(jednostki) in capsys.readouterr().out


@pytest.mark.parametrize(
    ("ile", "rzeczownik"),
    [(1, "jednostka"), (2, "jednostki"), (5, "jednostek"), (22, "jednostki")],
)
def test_liczba_jednostek_w_wierszu_zbiorczym_jest_odmieniona(
    ile: int, rzeczownik: str, rejestr_22p: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Wiersz zbiorczy odmienia rzeczownik według liczby: „1 jednostka”, „2 jednostki”, „5 jednostek”, „22 jednostki”."""
    jednostki = [f"art. {n}" for n in range(1, ile + 1)]
    monkeypatch.setattr(sprawdz_przepisy, "pary_jednostek", lambda eli: jednostki if eli == ELI_PIT else [])
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    pozycja = _pozycja_zmiany("DU/2026/1371", {"Akty zmienione": [{"id": ELI_PIT, "date": "2026-12-01"}]})
    raport = _czujka.Raport()

    sprawdz_przepisy.sprawdz_zmiany_eli(raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "")

    tresc = raport.zmiany[0].tresc
    nazwa = sprawdz_przepisy.AKTY_BAZOWE[ELI_PIT].nazwa
    assert f"- {ile} {rzeczownik} w {nazwa} (`{ELI_PIT}`): do ręcznego sprawdzenia" in tresc
    assert ("i jeszcze" in tresc) is (ile > 20)


def test_zmiana_brzmienia_w_tekscie_jednolitym_daje_zgloszenie(rejestr_22p: None) -> None:
    """Po ogłoszeniu tekstu jednolitego z nowym ustępem 1 skrót się różni: zgłoszenie z zapisanym i nowym tekstem."""
    skroty = {_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", ("DU/2026/1371",), _skrot_przed())}
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(_tj_pozycja()), od=OD, skroty=skroty,
        czytaj=lambda eli: _zloty_tekst("art22p-ust1-po-DU2026-1371.txt"),
    )
    assert len(raport.zmiany) == 1
    assert f"- {ART_22P} w" in raport.zmiany[0].tresc
    assert "ZMIANA BRZMIENIA względem DU/2026/592" in raport.zmiany[0].tresc


def test_brzmienie_bez_zmiany_nie_daje_wiersza_o_jednostce(rejestr_22p: None) -> None:
    skroty = {_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", (), _skrot_przed())}
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(_tj_pozycja()), od=OD, skroty=skroty,
        czytaj=lambda eli: _zloty_tekst("art22p-przed-DU2026-1371.txt"),
    )
    assert len(raport.zmiany) == 1
    assert "ZMIANA BRZMIENIA" not in raport.zmiany[0].tresc
    assert "do ręcznego sprawdzenia" not in raport.zmiany[0].tresc
    assert any("brzmienie bez zmiany" in wiersz for wiersz in raport.sprawdzone)


def test_brak_zapisanego_skrotu_idzie_do_recznego_sprawdzenia(rejestr_22p: None) -> None:
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(_tj_pozycja()), od=OD, skroty={},
        czytaj=lambda eli: _zloty_tekst("art22p-przed-DU2026-1371.txt"),
    )
    assert "brak zapisanego skrótu" in raport.zmiany[0].tresc


def test_jednostki_nie_ma_w_tekscie_tj_idzie_do_recznego_sprawdzenia(rejestr_22p: None) -> None:
    skroty = {_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", (), _skrot_przed())}
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(_tj_pozycja()), od=OD, skroty=skroty,
        czytaj=lambda eli: "Art. 1.\n1. Ustawa.\n",
    )
    assert f"nie znaleziono jednostki w {TJ_FIKCYJNY}" in raport.zmiany[0].tresc


def test_nieodczytany_tekst_daje_ostrzezenie_i_wiersz(rejestr_22p: None) -> None:
    skroty = {_klucz_22p(): sprawdz_przepisy.SkrotJednostki("DU/2026/592", (), _skrot_przed())}

    def bez_pdf(eli: str) -> str:
        raise _czujka.BladZrodla("brak PDF")

    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, _zmiana_w_oknie(_tj_pozycja()), od=OD, skroty=skroty, czytaj=bez_pdf)
    assert any("nie odczytano tekstu" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert f"nie odczytano tekstu {TJ_FIKCYJNY}" in raport.zmiany[0].tresc


def test_zepsuty_plik_skrotow_to_ostrzezenie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plik = tmp_path / "przepisy_skroty.json"
    plik.write_text("to nie jest json", encoding="utf-8")
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_SKROTOW", plik)
    raport = _czujka.Raport()
    assert sprawdz_przepisy._skroty_z_pliku(raport) == {}
    assert raport.ostrzezenia and str(plik) in raport.ostrzezenia[0]


def test_skroty_zapis_i_odczyt_sa_zgodne(tmp_path: Path) -> None:
    plik = tmp_path / "skroty.json"
    wpis = sprawdz_przepisy.SkrotJednostki("DU/2026/592", ("DU/2026/1371",), "ab" * 32)
    sprawdz_przepisy.zapisz_skroty({"DU/1991/350#art. 22p ust. 1": wpis}, plik)
    assert sprawdz_przepisy.wczytaj_skroty(plik) == {"DU/1991/350#art. 22p ust. 1": wpis}
    assert sprawdz_przepisy.wczytaj_skroty(tmp_path / "brak.json") == {}


def test_zapisz_skroty_aktow_nadpisuje_wyciete_i_zachowuje_nieczytelne(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Zapis bierze bieżący tekst jednolity; jednostka bez wycięcia dostaje ostrzeżenie, a jej dawny wpis zostaje."""
    plik = tmp_path / "przepisy_skroty.json"
    stary = sprawdz_przepisy.SkrotJednostki("DU/2025/1", (), "00" * 32)
    sprawdz_przepisy.zapisz_skroty({sprawdz_przepisy.klucz_skrotu(ELI_PIT, "art. 22p ust. 9"): stary}, plik)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_SKROTOW", plik)
    monkeypatch.setattr(
        sprawdz_przepisy.rr,
        "REGULY",
        (
            sprawdz_przepisy.rr.Regula(
                "pit_koszty_bez_rachunku", Decimal("1"), date(2026, 1, 1), date(2027, 12, 31), "test",
                podstawy=(
                    sprawdz_przepisy.rr.Podstawa(ELI_PIT, ART_22P),
                    sprawdz_przepisy.rr.Podstawa(ELI_PIT, "art. 22p ust. 9"),
                ),
            ),
        ),
    )
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(ELI_PIT),
        json.dumps({"references": {"Inf. o tekście jednolitym": [{"id": "DU/2025/163"}, {"id": "DU/2026/592"}]}}),
    )
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow("DU/2026/592"),
        json.dumps({"references": {"Nowelizacje po tekście jednolitym": [{"id": "DU/2026/1371"}]}}),
    )
    monkeypatch.setattr(sprawdz_przepisy, "tekst_aktu", lambda pobierz, eli: _zloty_tekst("art22p-przed-DU2026-1371.txt"))
    raport = _czujka.Raport()
    sprawdz_przepisy.zapisz_skroty_aktow(raport, zrodla, akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")})

    zapisane = sprawdz_przepisy.wczytaj_skroty(plik)
    assert zapisane[_klucz_22p()] == sprawdz_przepisy.SkrotJednostki("DU/2026/592", ("DU/2026/1371",), _skrot_przed())
    assert zapisane[sprawdz_przepisy.klucz_skrotu(ELI_PIT, "art. 22p ust. 9")] == stary
    assert any("art. 22p ust. 9" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


# --- --zapisz-skroty: zmieniony skrót zostaje stary, dopóki człowiek nie poda klucza ---

ELI_ZAPIS = "DU/2026/9998"
TEKST_ZAPIS = "Art. 5.\n1. Pierwszy ustęp.\n2. Drugi ustęp.\n"
KLUCZ_ZAPIS_1 = sprawdz_przepisy.klucz_skrotu(ELI_ZAPIS, "art. 5 ust. 1")
KLUCZ_ZAPIS_2 = sprawdz_przepisy.klucz_skrotu(ELI_ZAPIS, "art. 5 ust. 2")


def _sha_tekstu(brzmienie: str) -> str:
    return hashlib.sha256(brzmienie.encode("utf-8")).hexdigest()


def _zapis_skrotow_w_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stary: dict[str, sprawdz_przepisy.SkrotJednostki] | None
) -> tuple[Path, Path]:
    """Jeden akt z dwiema jednostkami, tekst podstawiony bez sieci; zwraca pliki skrótów i brzmień.

    `stary=None` zostawia brak pliku skrótów.
    """
    plik_skrotow = tmp_path / "przepisy_skroty.json"
    plik_brzmien = tmp_path / "brzmienia.json"
    if stary is not None:
        sprawdz_przepisy.zapisz_skroty(stary, plik_skrotow)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_SKROTOW", plik_skrotow)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_BRZMIEN", plik_brzmien)
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    monkeypatch.setattr(sprawdz_przepisy, "AKTY_BAZOWE", {ELI_ZAPIS: sprawdz_przepisy.AktBazowy("test")})
    monkeypatch.setattr(
        sprawdz_przepisy,
        "pary_jednostek",
        lambda eli: ["art. 5 ust. 1", "art. 5 ust. 2"] if eli == ELI_ZAPIS else [],
    )
    monkeypatch.setattr(sprawdz_przepisy, "biezacy_tekst", lambda pobierz, eli: ("DU/2026/77", ()))
    monkeypatch.setattr(sprawdz_przepisy, "tekst_aktu", lambda pobierz, eli: TEKST_ZAPIS)
    return plik_skrotow, plik_brzmien


def test_zapisz_skroty_bez_klucza_zostawia_zmieniona_jednostke_stara(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Jednostka z innym skrótem niż zapisany zostaje ze starym wpisem i daje ostrzeżenie w logu;
    nowa jednostka zapisuje się od razu, a brzmienia.json dostaje bieżący skrót obu."""
    stary = sprawdz_przepisy.SkrotJednostki("DU/2025/1", (), "00" * 32)
    plik_skrotow, plik_brzmien = _zapis_skrotow_w_tmp(tmp_path, monkeypatch, {KLUCZ_ZAPIS_1: stary})

    assert sprawdz_przepisy.main(["--zapisz-skroty"]) == 1

    zapisane = sprawdz_przepisy.wczytaj_skroty(plik_skrotow)
    assert zapisane[KLUCZ_ZAPIS_1] == stary
    assert zapisane[KLUCZ_ZAPIS_2] == sprawdz_przepisy.SkrotJednostki("DU/2026/77", (), _sha_tekstu("2. Drugi ustęp."))
    assert json.loads(plik_brzmien.read_text(encoding="utf-8")) == {
        KLUCZ_ZAPIS_1: _sha_tekstu("1. Pierwszy ustęp.")[:12],
        KLUCZ_ZAPIS_2: _sha_tekstu("2. Drugi ustęp.")[:12],
    }
    assert f"brzmienie zmienione względem DU/2025/1, obejrzyj i uruchom --zapisz-skroty '{KLUCZ_ZAPIS_1}'" in capsys.readouterr().out


def test_zapisz_skroty_z_kluczem_przyjmuje_zmiane_bez_ostrzezenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Podany w poleceniu klucz nadpisuje stary wpis i nie zostawia ostrzeżenia, więc bieg kończy się zielono."""
    stary = sprawdz_przepisy.SkrotJednostki("DU/2025/1", (), "00" * 32)
    plik_skrotow, _plik_brzmien = _zapis_skrotow_w_tmp(tmp_path, monkeypatch, {KLUCZ_ZAPIS_1: stary})

    assert sprawdz_przepisy.main(["--zapisz-skroty", KLUCZ_ZAPIS_1]) == 0

    zapisane = sprawdz_przepisy.wczytaj_skroty(plik_skrotow)
    assert zapisane[KLUCZ_ZAPIS_1] == sprawdz_przepisy.SkrotJednostki("DU/2026/77", (), _sha_tekstu("1. Pierwszy ustęp."))
    assert zapisane[KLUCZ_ZAPIS_2] == sprawdz_przepisy.SkrotJednostki("DU/2026/77", (), _sha_tekstu("2. Drugi ustęp."))


def test_zapisz_skroty_nieznany_klucz_to_blad_i_nic_sie_nie_zapisuje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Klucz, którego nie ma w rejestrze, daje kod 1 i nie rusza pliku skrótów ani brzmień."""
    stary = sprawdz_przepisy.SkrotJednostki("DU/2025/1", (), "00" * 32)
    plik_skrotow, plik_brzmien = _zapis_skrotow_w_tmp(tmp_path, monkeypatch, {KLUCZ_ZAPIS_1: stary})
    przed = plik_skrotow.read_bytes()

    assert sprawdz_przepisy.main(["--zapisz-skroty", "DU/2026/9998#art. 9 ust. 9"]) == 1

    assert plik_skrotow.read_bytes() == przed
    assert not plik_brzmien.exists()


@pytest.mark.parametrize("dodatkowe", [[], [KLUCZ_ZAPIS_1]], ids=["bez_klucza", "z_kluczem"])
def test_zapisz_skroty_zepsuty_plik_zostaje_bajt_w_bajt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dodatkowe: list[str]
) -> None:
    """Plik skrótów, którego nie da się wczytać, nie jest nadpisywany ani bez klucza, ani z kluczem: kod 1 i te same bajty.

    Brzmienia odczytane w biegu idą do brzmienia.json, więc karty nadal widzą bieżące skróty.
    """
    plik_skrotow, plik_brzmien = _zapis_skrotow_w_tmp(tmp_path, monkeypatch, None)
    plik_skrotow.write_text("{to nie jest json", encoding="utf-8", newline="\n")
    przed = plik_skrotow.read_bytes()

    assert sprawdz_przepisy.main(["--zapisz-skroty", *dodatkowe]) == 1

    assert plik_skrotow.read_bytes() == przed
    assert "plik skrótów nietknięty" in capsys.readouterr().out
    assert json.loads(plik_brzmien.read_text(encoding="utf-8")) == {
        KLUCZ_ZAPIS_1: _sha_tekstu("1. Pierwszy ustęp.")[:12],
        KLUCZ_ZAPIS_2: _sha_tekstu("2. Drugi ustęp.")[:12],
    }


def test_zapisz_skroty_bez_pliku_to_pierwszy_zapis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Brak pliku skrótów to nie błąd: pierwszy `--zapisz-skroty` tworzy go z obu jednostek i kończy się zielono."""
    plik_skrotow, _plik_brzmien = _zapis_skrotow_w_tmp(tmp_path, monkeypatch, None)
    assert not plik_skrotow.exists()

    assert sprawdz_przepisy.main(["--zapisz-skroty"]) == 0

    assert sprawdz_przepisy.wczytaj_skroty(plik_skrotow) == {
        KLUCZ_ZAPIS_1: sprawdz_przepisy.SkrotJednostki("DU/2026/77", (), _sha_tekstu("1. Pierwszy ustęp.")),
        KLUCZ_ZAPIS_2: sprawdz_przepisy.SkrotJednostki("DU/2026/77", (), _sha_tekstu("2. Drugi ustęp.")),
    }


def test_skroty_w_pliku_dotycza_tylko_jednostek_z_rejestru() -> None:
    """Każdy wpis skrótów ma akt bazowy i jednostkę, które rejestr reguł faktycznie cytuje."""
    for klucz in sprawdz_przepisy.wczytaj_skroty(sprawdz_przepisy.PLIK_SKROTOW):
        eli, jednostka = klucz.split("#", 1)
        assert eli in sprawdz_przepisy.AKTY_BAZOWE
        assert jednostka in sprawdz_przepisy.pary_jednostek(eli)


def test_pdftotext_brak_programu_to_blad_zrodla(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sprawdz_przepisy.shutil, "which", lambda nazwa: None)
    with pytest.raises(_czujka.BladZrodla, match="pdftotext"):
        sprawdz_przepisy.tekst_pdf(b"%PDF-1.4")


def test_zgloszenie_zmiany_ustawy_o_swiadczeniach_wymienia_klucz_skladki_minimalnej() -> None:
    """Zmiana DU/2004/2135 wymienia klucz minimalnej podstawy składki zdrowotnej (art. 81), bo jest w `podstawy` reguł."""
    assert "`podstawa_minimalna_skladki_zdrowotnej` (art. 81)" in sprawdz_przepisy.klucze_aktu("DU/2004/2135")
    pozycja = _pozycja_zmiany("DU/2026/1300", {"Akty zmienione": [{"id": "DU/2004/2135", "date": "2026-12-01"}]})
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "")
    assert len(raport.zmiany) == 1
    assert "`podstawa_minimalna_skladki_zdrowotnej` (art. 81)" in raport.zmiany[0].tresc


def test_nowy_tekst_jednolity_daje_zgloszenie_z_eli_datami_i_kluczami(rejestr_22p: None) -> None:
    """Nowy t.j. niesie swój ELI, datę ogłoszenia i wejścia w życie oraz klucze rejestru z datą aktu bazowego."""
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset())
    pozycja = {**_tj_pozycja(), "displayAddress": "Dz.U. 2026 poz. 592", "promulgation": "2026-12-01", "entryIntoForce": "2026-12-01"}
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, nowy tekst jednolity Dz.U. 2026 poz. 592"
    ]
    tresc = raport.zmiany[0].tresc
    assert f"Adres: Dz.U. 2026 poz. 592 ({TJ_FIKCYJNY})" in tresc
    assert "Ogłoszenie tego aktu: 2026-12-01. Wejście w życie tego aktu: 2026-12-01." in tresc
    assert "akt bazowy z dnia 1991-07-26, w życiu od 1992-01-01: ogłasza tekst jednolity, data odnośnika 2026-12-01" in tresc
    assert f"`pit_koszty_bez_rachunku` ({ART_22P})" in tresc
    assert "wszystkie klucze tego aktu, bo API nie podaje zmienionych jednostek" in tresc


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
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, zmiana Dz.U. 2026 poz. 1800, wejście w życie 2027-03-01"
    ]
    assert "1992" not in raport.zmiany[0].tytul
    assert "akt bazowy z dnia 1991-07-26, w życiu od 1992-01-01: zmienia, data odnośnika 2027-03-01" in raport.zmiany[0].tresc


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
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: ustawa o podatku dochodowym od osób fizycznych, nowy akt wykonawczy Dz.U. 2026 poz. 1695, wejście w życie 2026-12-16"
    ]
    assert "wydany na podstawie; klucze rejestru:" in raport.zmiany[0].tresc


def test_zapamietany_odnosnik_nie_daje_zgloszenia() -> None:
    pamiec = _pamiec_pusta()
    pamiec[ELI_PIT] = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))
    pozycja = _pozycja_zmiany("DU/2026/1800", {"Akty zmienione": [{"id": ELI_PIT, "date": "2027-03-01"}]})
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(
        raport, _zmiana_w_oknie(pozycja), od=OD, skroty={}, czytaj=lambda eli: "", zapamietane=pamiec,
    )
    assert raport.zmiany == []
    assert raport.ostrzezenia == []


def test_akt_bez_wpisu_w_pamieci_to_ostrzezenie() -> None:
    pamiec = _pamiec_pusta()
    del pamiec[ELI_PIT]
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, FikcyjneZrodla(), od=OD, skroty={}, zapamietane=pamiec)
    assert any(f"brak zapamiętanych odnośników {ELI_PIT}" in ostrzezenie for ostrzezenie in raport.ostrzezenia)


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
        akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")},
    )
    assert sprawdz_przepisy.wczytaj_odnosniki(plik)[ELI_PIT] == sprawdz_przepisy.StanAktu(
        "1991-07-26", "1992-01-01", frozenset({"DU/2026/1800", "DU/2026/1695", "DU/2026/592"})
    )
    assert raport.ostrzezenia == []


def _metadane_pit_z_odnosnikami(zmieniajace: list[str]) -> str:
    return json.dumps(
        {
            "announcementDate": "1991-07-26",
            "entryIntoForce": "1992-01-01",
            "references": {"Akty zmieniające": [{"id": eli} for eli in zmieniajace]},
        }
    )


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

    sprawdz_przepisy.zapisz_odnosniki_aktow(raport, zrodla, akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")})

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
        raport, zrodla, przyjete=frozenset({"DU/2026/1900"}), akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")}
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
        raport, zrodla, przyjete=frozenset({"DU/2026/9999"}), akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")}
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
        akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test"), eli_vat: sprawdz_przepisy.AktBazowy("test")},
    )

    stan = sprawdz_przepisy.wczytaj_odnosniki(plik)
    assert stan[ELI_PIT] == sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))
    assert stan[eli_vat] == sprawdz_przepisy.StanAktu(
        "2004-02-11", "2004-05-01", frozenset({"DU/2026/1901", "DU/2026/1902"})
    )
    assert raport.ostrzezenia == []
    assert f"{eli_vat}: zainicjowano wpis aktu w przepisy_odnosniki.json, odnośników: 2" in raport.sprawdzone


def test_zapisz_odnosniki_z_nieprzyjetym_starym_zapisuje_tylko_wpis_nowego_aktu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plik ma dwa stare akty. Jeden dostał nowy odnośnik, którego nie przyjęto. Trzeci akt wpisu w pliku nie ma.

    Zapisuje się tylko wpis trzeciego aktu. Wpisy starych aktów zostają co do bajtu, a ostrzeżenie dalej wymienia
    nieprzyjęty odnośnik DU/2026/1900.
    """
    eli_vat = "DU/2004/535"
    eli_nowy = "DU/1966/151"
    plik = tmp_path / "przepisy_odnosniki.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    stan_pit = sprawdz_przepisy.StanAktu("1991-07-26", "1992-01-01", frozenset({"DU/2026/1800"}))
    stan_vat = sprawdz_przepisy.StanAktu("2004-02-11", "2004-05-01", frozenset({"DU/2026/1901"}))
    # Stare wpisy jak w repo: sam klucz `odnosniki`, bez `z_dnia` i `w_zyciu_od` (przed c69c17b40 tak wyglądał plik).
    # Gdyby test budował je przez `zapisz_odnosniki`, dostałyby te pola i test nie wykryłby zmiany bajtów.
    plik.write_text(
        "{\n"
        ' "DU/1991/350": {\n'
        '  "odnosniki": [\n'
        '   "DU/2026/1800"\n'
        "  ]\n"
        " },\n"
        ' "DU/2004/535": {\n'
        '  "odnosniki": [\n'
        '   "DU/2026/1901"\n'
        "  ]\n"
        " }\n"
        "}\n",
        encoding="utf-8",
        newline="\n",
    )
    przed = plik.read_text(encoding="utf-8")
    assert "z_dnia" not in przed
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800", "DU/2026/1900"])
    )
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(eli_vat),
        json.dumps(
            {
                "announcementDate": "2004-02-11",
                "entryIntoForce": "2004-05-01",
                "references": {"Akty zmieniające": [{"id": "DU/2026/1901"}]},
            }
        ),
    )
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow(eli_nowy),
        json.dumps(
            {
                "announcementDate": "1966-06-17",
                "entryIntoForce": "1966-07-01",
                "references": {"Akty zmieniające": [{"id": "DU/2026/1902"}]},
            }
        ),
    )
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(
        raport,
        zrodla,
        akty={
            ELI_PIT: sprawdz_przepisy.AktBazowy("test"),
            eli_vat: sprawdz_przepisy.AktBazowy("test"),
            eli_nowy: sprawdz_przepisy.AktBazowy("test"),
        },
    )

    nowy = plik.read_text(encoding="utf-8")
    stan = sprawdz_przepisy.wczytaj_odnosniki(plik)
    # Stary wpis nie ma dat (`z_dnia`, `w_zyciu_od`), więc porównujemy tylko odnośniki, które w nim są.
    assert stan[ELI_PIT].odnosniki == stan_pit.odnosniki
    assert stan[ELI_PIT].z_dnia is None
    assert stan[ELI_PIT].w_zyciu_od is None
    assert stan[eli_vat].odnosniki == stan_vat.odnosniki
    assert stan[eli_vat].z_dnia is None
    assert stan[eli_vat].w_zyciu_od is None
    assert stan[eli_nowy] == sprawdz_przepisy.StanAktu("1966-06-17", "1966-07-01", frozenset({"DU/2026/1902"}))
    # Wpisy starych aktów to ciąg bajtów między nawiasami pliku; po dopisaniu nowego wpisu ten ciąg zostaje w pliku.
    assert przed[len("{\n") : -len("}\n")] in nowy
    assert any("DU/2026/1900" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert f"{eli_nowy}: zainicjowano wpis aktu w przepisy_odnosniki.json, odnośników: 1" in raport.sprawdzone


def test_zapisz_odnosniki_aktow_bez_pliku_nadal_odmawia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Brakujący plik to brak pamięci, nie poprawnie wczytany stan: nowe odnośniki bez podania nadal odmawiają."""
    plik = tmp_path / "brak.json"
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_ODNOSNIKOW", plik)
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow(ELI_PIT), _metadane_pit_z_odnosnikami(["DU/2026/1800"]))
    raport = _czujka.Raport()

    sprawdz_przepisy.zapisz_odnosniki_aktow(raport, zrodla, akty={ELI_PIT: sprawdz_przepisy.AktBazowy("test")})

    assert not plik.exists()
    assert any("DU/2026/1800" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert raport.sprawdzone == []


def test_plik_odnosnikow_w_repo_ma_stan_kazdego_aktu_bazowego() -> None:
    """Plik zapisany `--zapisz-odnosniki`: bez wpisu aktu czujka ostrzega przy każdym biegu."""
    plik = Path(sprawdz_przepisy.__file__).resolve().parent / "przepisy_odnosniki.json"
    assert set(sprawdz_przepisy.wczytaj_odnosniki(plik)) == set(sprawdz_przepisy.AKTY_BAZOWE)


def test_zmiana_ustawy_o_rynku_pracy_z_1728_nie_zglasza_ponownie_w_repo() -> None:
    """DU/2026/1728 zmienia ustawę o rynku pracy (DU/2025/620). Odnośnik zapisany w repo,
    więc bieg czujki nie zakłada zgłoszenia od nowa."""
    plik = Path(sprawdz_przepisy.__file__).resolve().parent / "przepisy_odnosniki.json"
    zapamietane = sprawdz_przepisy.wczytaj_odnosniki(plik)
    assert "DU/2026/1728" in zapamietane["DU/2025/620"].odnosniki
    referencje = {"Akty zmienione": [{"id": "DU/2025/620", "date": "2028-01-01"}]}
    dotkniete = sprawdz_przepisy.dotkniete_akty(
        referencje, sprawdz_przepisy.AKTY_BAZOWE, zapamietane, "DU/2026/1728"
    )
    assert dotkniete == []


# --- Karty podatkowe: jednostki z kart wchodzą do rejestru brzmień ---

ELI_KKS = "DU/1999/930"
TEKST_KKS_PO = """Art. 16.
§ 1. Nie podlega karze sprawca, który zawiadomił organ.
§ 5. Zmieniony paragraf szósty.
"""


def _zapisz_karte(katalog: Path, kod: str, eli: str, jednostka: str) -> None:
    """Minimalna karta w kształcie TOML: jedno wyjście z jedną podstawą."""
    (katalog / f"{kod}.toml").write_text(
        f'kod = "{kod}"\n\n[[wyjscia]]\nkod = "w1"\n\n[[wyjscia.podstawy]]\neli = "{eli}"\njednostka = "{jednostka}"\n',
        encoding="utf-8",
        newline="\n",
    )


def test_pary_jednostek_dodaje_jednostki_z_kart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Akt bez jednostek w rejestrze reguł wchodzi do czujki przez kartę, która go cytuje."""
    _zapisz_karte(tmp_path, "B01", ELI_KKS, "art. 16 § 5")
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)

    assert sprawdz_przepisy.pary_jednostek(ELI_KKS) == ["art. 16 § 5"]
    assert sprawdz_przepisy.karty_jednostki(ELI_KKS, "art. 16 § 5") == ("B01",)
    assert sprawdz_przepisy.karty_jednostki(ELI_KKS, "art. 16 § 1") == ()


def test_zmiana_brzmienia_jednostki_z_karty_wymienia_karte(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Zgłoszenie o zmianie brzmienia art. 16 § 5 KKS niesie nazwę karty, która tę podstawę cytuje."""
    _zapisz_karte(tmp_path, "B01", ELI_KKS, "art. 16 § 5")
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    zapisany = sprawdz_przepisy.SkrotJednostki(
        "DU/2000/1", (), sprawdz_przepisy.skrot_brzmienia("Zmieniony paragraf piąty.")
    )
    pozycja = {"ELI": "DU/2026/9999", "title": "ustawa zmieniająca KKS"}

    wiersze = sprawdz_przepisy.jednostki_zmiany(
        pozycja,
        [(ELI_KKS, sprawdz_przepisy.TEKST_JEDNOLITY, None)],
        {ELI_KKS: sprawdz_przepisy.AktBazowy("ustawa - Kodeks karny skarbowy")},
        {sprawdz_przepisy.klucz_skrotu(ELI_KKS, "art. 16 § 5"): zapisany},
        lambda eli: TEKST_KKS_PO,
        _czujka.Raport(),
    )

    assert len(wiersze) == 1
    assert "ZMIANA BRZMIENIA" in wiersze[0]
    assert "karty: B01" in wiersze[0]


def test_brzmienie_jednostki_bez_karty_nie_ma_nazwy_karty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Jednostka, której żadna karta nie cytuje, zostaje w zgłoszeniu bez dopisku o kartach."""
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    zapisany = sprawdz_przepisy.SkrotJednostki(
        "DU/2000/1", (), sprawdz_przepisy.skrot_brzmienia("Zmieniony paragraf piąty.")
    )
    wiersze = sprawdz_przepisy.jednostki_zmiany(
        {"ELI": "DU/2026/9999"},
        [(ELI_KKS, sprawdz_przepisy.TEKST_JEDNOLITY, None)],
        {ELI_KKS: sprawdz_przepisy.AktBazowy("ustawa - Kodeks karny skarbowy")},
        {sprawdz_przepisy.klucz_skrotu(ELI_KKS, "art. 16 § 5"): zapisany},
        lambda eli: TEKST_KKS_PO,
        _czujka.Raport(),
    )

    assert wiersze == []


def test_jednostka_karty_bez_odczytanego_tekstu_dostaje_znacznik(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Akt bez odczytu w tym biegu nie zostawia starego skrótu po cichu: jednostka karty dostaje znacznik."""
    _zapisz_karte(tmp_path, "B01", ELI_KKS, "art. 16 § 5")
    monkeypatch.setattr(sprawdz_przepisy, "KATALOG_KART", tmp_path)
    monkeypatch.setattr(sprawdz_przepisy, "PLIK_SKROTOW", tmp_path / "przepisy_skroty.json")
    klucz = sprawdz_przepisy.klucz_skrotu(ELI_KKS, "art. 16 § 5")

    def bez_sieci(adres: str) -> bytes:
        raise sprawdz_przepisy.BladZrodla(f"brak sieci: {adres}")

    odczytane = sprawdz_przepisy.zapisz_skroty_aktow(
        _czujka.Raport(), bez_sieci, akty={ELI_KKS: sprawdz_przepisy.AktBazowy("ustawa - Kodeks karny skarbowy")}
    )
    nieodczytane = sprawdz_przepisy.nieodczytane_jednostki_kart(odczytane)
    assert nieodczytane == {klucz: ("B01",)}

    plik = tmp_path / "brzmienia.json"
    sprawdz_przepisy.zapisz_brzmienia({}, plik, nieodczytane=nieodczytane)
    assert json.loads(plik.read_text(encoding="utf-8")) == {klucz: sprawdz_przepisy.NIEODCZYTANO}
    assert sprawdz_przepisy.nieodczytane_jednostki_kart({klucz}) == {}
