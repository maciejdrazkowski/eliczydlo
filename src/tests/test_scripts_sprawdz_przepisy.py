"""Testy czujki przepisów (`scripts/sprawdz_przepisy.py`) na złotych próbkach u źródeł.

Próbki w `dane/czujka_przepisy/` to rzeczywiste odpowiedzi API ELI Sejmu,
kanałów RSS i wydań CIRFMF/ksef-api (dane publiczne urzędowe, bez danych
osobowych). Zmiany ELI są zapisane w dwóch stronach odpowiedzi: pełna
pierwsza strona i resztka; przy aktach dotykających aktów bazowych zostały
pola czytane przez skrypt, przy pozostałych tylko identyfikator i status.
Każdy test podstawia własny pobieracz (słownik adres -> bajty), więc nic nie
wychodzi do sieci. Liczby w asercjach policzone z treści próbek: obie strony
zmian ELI mają 205 pozycji, z których 12 dotyka aktów bazowych (pięć
tekstów jednolitych aktów bazowych i siedem nowelizacji z datą wejścia w
życie w oknie, w tym dwie z resztki na drugiej stronie); próbka GUS ma 4
pozycje pasujące do fraz, wszystkie sprzed okna; wydania KSeF mają jedno
wydanie w oknie i dwa starsze opublikowane.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from collections.abc import Iterator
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
    assert len(raport.zmiany) == 12, [z.tytul for z in raport.zmiany]
    # Dwie nowelizacje leżą na drugiej stronie: bez czytania do końca ich nie ma.
    assert any(z.tytul.endswith("(DU/2026/1605)") for z in raport.zmiany)
    assert any(z.tytul.endswith("(DU/2026/1609)") for z in raport.zmiany)
    assert raport.sprawdzone[-1] == f"zmiany ELI od {OD}: 205 zmian, 12 dotyka aktów bazowych"


def test_niedostepna_druga_strona_ostrzezenie_a_pierwsza_dzieje() -> None:
    zrodla = zrodla_zmian_eli()
    zrodla.bez(sprawdz_przepisy.adres_zmian(OD, offset=200))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "wczytano 200 zmian" in raport.ostrzezenia[0]
    # Zgłoszenia z pierwszej strony zostają; z resztki nie ma nikogo.
    assert len(raport.zmiany) == 10
    assert all("DU/2026/1605" not in z.tytul and "DU/2026/1609" not in z.tytul for z in raport.zmiany)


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
    assert tytuly.count("Przepisy: zmiana aktu pilnowanego przez program — Dz.U. 2026 poz. 1585 (DU/2026/1585)") == 1
    tresc = next(z.tresc for z in raport.zmiany if z.tytul.endswith("(DU/2026/1585)"))
    assert tresc.count("zmienia od 2027-01-01") == 3
    assert "`DU/1998/930`" in tresc and "`DU/1992/86`" in tresc and "`DU/1991/350`" in tresc


def test_akt_zmieniajacy_vat_daje_klucz_rejestru_w_tresci() -> None:
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    zmiana = next(z for z in raport.zmiany if z.tytul.endswith("(DU/2026/1556)"))
    assert "`DU/2004/535`" in zmiana.tresc
    assert "zmienia od 2026-12-10" in zmiana.tresc
    assert "`limit_zwolnienia_vat_art113`" in zmiana.tresc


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
    assert sum(z.tytul.endswith("(DU/2026/1605)") for z in raport.zmiany) == 1
    assert any("powtórzonych wpisów" in s for s in raport.sprawdzone)
    assert raport.ostrzezenia == []


def test_stara_nowelizacja_podbita_w_rejestrze_nie_daje_zgloszenia() -> None:
    """DU/2021/2376 i DU/2020/568 zmieniały akt bazowy latami temu; rejestr podbił ich metadane.

    Data wejścia w życie zmiany sprzed okna zamyka sprawę, inaczej te same
    akty wracałyby zgłoszeniem bieg po biegu. Nowelizacja z datą w oknie
    zostaje.
    """
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any(z.tytul.endswith("(DU/2021/2376)") for z in raport.zmiany)
    assert not any(z.tytul.endswith("(DU/2020/568)") for z in raport.zmiany)
    assert any(z.tytul.endswith("(DU/2026/1556)") for z in raport.zmiany)


def test_samoistna_zmiana_aktu_bazowego_daje_zgloszenie() -> None:
    """Nowy tekst jednolity uderza w metadane samego aktu bazowego: zgłoszenie bez odnośników."""
    zrodla = zrodla_zmian_eli()
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    zmiana = next(z for z in raport.zmiany if z.tytul.endswith("(DU/1991/350)"))
    assert "metadane samego aktu bazowego" in zmiana.tresc
    assert "akt posiada tekst jednolity" in zmiana.tresc
    assert "Ustawa z dnia 26 lipca 1991 r. o podatku dochodowym od osób fizycznych" in zmiana.tresc


def test_status_poza_zgloszeniowym_pomija_akt_zmieniajacy() -> None:
    zrodla = zrodla_zmian_eli()
    dane = _zloty_json("eli-changes-acts-since.json")
    next(i for i in dane["items"] if i.get("ELI") == "DU/2026/1556")["status"] = "akt objęty tekstem jednolitym"
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), json.dumps(dane).encode())
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert not any(z.tytul.endswith("(DU/2026/1556)") for z in raport.zmiany)
    assert any(
        "pominięto Dz.U. 2026 poz. 1556" in s and "akt objęty tekstem jednolitym" in s for s in raport.sprawdzone
    )
    assert len(raport.zmiany) == 11


# --- Tytuły ELI (dane z próbek wyszukiwania) ---


def test_obwieszczenie_zdrowotne_nowe_a_poprzednicy_znane() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_szczegolow("MP/2026/1163"), _zloty("eli-act-details-MP-2026-1163.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(
        raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == "kwoty składki na ubezpieczenie zdrowotne"]
    )
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: nowy akt dla frazy „kwoty składki na ubezpieczenie zdrowotne” — M.P. 2026 poz. 1163 (MP/2026/1163)"
    ]
    assert "art. 30c ust. 2c" in raport.zmiany[0].tresc
    assert sprawdz_przepisy.adres_szczegolow("MP/2026/1163") in zrodla.odebrane
    assert raport.ostrzezenia == []


def test_rozporzadzenie_min_wyn_nowe_a_poprzednicy_znane() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _zloty("eli-search-title-min-wyn.json"))
    zrodla.dodaj(
        sprawdz_przepisy.adres_szczegolow("DU/2026/1213"),
        json.dumps({"ELI": "DU/2026/1213", "references": {"Podstawa prawna z art.": [{"id": "DU/2002/1679", "art": "art. 2 ust. 5"}]}}).encode(),
    )
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == "minimalnego wynagrodzenia"])
    assert [z.tytul for z in raport.zmiany] == [
        "Przepisy: nowy akt dla frazy „minimalnego wynagrodzenia” — Dz.U. 2026 poz. 1213 (DU/2026/1213)"
    ]
    # Wejście w życie i podstawa prawna z próbek — obie wartości w asercjach niżej.
    assert "2027-01-01" in raport.zmiany[0].tresc
    assert "art. 2 ust. 5" in raport.zmiany[0].tresc
    assert all("DU/2025/1242" not in z.tytul for z in raport.zmiany)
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
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_tytuly_eli(
        raport, zrodla, frazy=[f for f in sprawdz_przepisy.FRAZY_TYTULOW if f.fraza == "kwoty składki na ubezpieczenie zdrowotne"]
    )
    assert len(raport.zmiany) == 1
    assert len(raport.ostrzezenia) == 1 and "szczegóły MP/2026/1163 niedostępne" in raport.ostrzezenia[0]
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
    """Pełny bieg: 15 zmian (12 z ELI, 2 z tytułów, 1 wydanie KSeF), zero ostrzeżeń, kod 0.

    Cztery komunikaty GUS i dwa starsze wydania KSeF wiszą w próbkach sprzed
    okna i zostają pominięte, więc liczby odpowiadają biegowi kontrolnemu na
    prawdziwych źródłach.
    """
    zrodla = zrodla_zlote()
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", zrodla)
    assert sprawdz_przepisy.main(["--od", OD]) == 0
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD)
    assert raport.ostrzezenia == []
    assert len(raport.zmiany) == 15, [z.tytul for z in raport.zmiany]
    assert sum(z.zrodlo == "ELI Sejmu: zmiany aktów" for z in raport.zmiany) == 12
    assert sum(z.zrodlo == "ELI Sejmu: wyszukiwanie po tytułach" for z in raport.zmiany) == 2
    assert sum(z.zrodlo.startswith("RSS:") for z in raport.zmiany) == 0
    assert sum(z.zrodlo == "GitHub: CIRFMF/ksef-api (wydania)" for z in raport.zmiany) == 1


def test_niedostepny_kanal_ostrzezenie_a_pozostale_zgloszenia_utworzone() -> None:
    zrodla = zrodla_zlote()
    zrodla.bez(sprawdz_przepisy.ADRES_RSS_GUS)
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "pominięto kanał GUS" in raport.ostrzezenia[0]
    assert len(raport.zmiany) == 15
    gh = FikcyjnyGh(otwarte=[])
    utworzone = _czujka.zglos(raport, gh, etykieta="przepisy")
    assert len(utworzone) == 15
    assert gh.wywolania[-1][:2] == ("issue", "create")


def test_main_zwraca_jeden_gdy_zrodla_niedostepne(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bieg bez sprawnego źródła nie może być zielony, choć zgłoszeń też brak."""
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", FikcyjneZrodla())
    assert sprawdz_przepisy.main(["--od", OD]) == 1
