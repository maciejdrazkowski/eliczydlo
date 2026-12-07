"""Testy czujki przepisów (`scripts/sprawdz_przepisy.py`) na złotych próbkach u źródeł.

Próbki w `dane/czujka_przepisy/` to rzeczywiste odpowiedzi API ELI Sejmu, kanałów
RSS i wydania CIRFMF/ksef-api z 7.12.2026 (dane publiczne urzędowe, bez danych
osobowych). Każdy test podstawia własny pobieracz (słownik adres -> bajty), więc
nic nie wychodzi do sieci. Liczby w asercjach policzone ręcznie z treści próbek:
złota próbka zmian ELI ma 5 pozycji, z których żadna nie dotyka aktów bazowych;
próbka GUS ma 4 pozycje pasujące do fraz z 10; próbki ZUS po 10 pozycji bez
trafień; wydania KSeF mają nowe 2.11.0 przy znanych 2.10.0 i 2.10.1.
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
#: Okno delty w testach: próbka zmian ELI ma wpisy z 3.12.2026, więc `since`
#: musi sięgać przed tę datę, żeby próbka była pełna.
OD = "2026-11-28T00:00:00"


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
        f"<item><title>{tytul}</title><pubDate>Mon, 23 Nov 2026 14:52:00 +0100</pubDate></item>" for tytul in tytuly
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Fikcyjny</title>{pozycje}</channel></rss>'.encode()


def zmiany_eli_z_probki(zmiany: dict) -> bytes:
    return json.dumps(zmiany).encode()


def zrodla_zlote() -> FikcyjneZrodla:
    """Wszystkie źródła biegu pełnego na złotych próbkach.

    Odpowiedź zmian ELI ma `totalCount` zgodne z liczbą pozycji: przy limicie
    `GRANICA_STRONY` odpowiedź u źródła nie jest obcięta, więc bieg bez
    ostrzeżeń odpowiada prawdziwemu biegowi, nie próbce z limitem domyślnym.
    """
    zrodla = FikcyjneZrodla()
    pelna_strona = _zloty_json("eli-changes-acts-since.json")
    pelna_strona["totalCount"] = len(pelna_strona["items"])
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), zmiany_eli_z_probki(pelna_strona))
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("kwoty składki na ubezpieczenie zdrowotne"), _zloty("eli-search-title-obw-zdrowotna.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("minimalnego wynagrodzenia"), _zloty("eli-search-title-min-wyn.json"))
    zrodla.dodaj(sprawdz_przepisy.adres_szukania("odsetek za zwłokę"), _zloty("eli-search-title-odsetki.json"))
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
    # Trzeci kanał ZUS (bieżące wyjaśnienia) nie ma próbki z 7.12.2026.
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[2][0], kanal_rss("Fikcyjne wyjaśnienie komórki merytorycznej"))
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    return zrodla


@pytest.fixture
def bez_tokenu(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield


# --- Zmiany ELI (dane z eli-changes-acts-since.json) ---


def test_akt_zmieniajacy_bazowy_daje_jedno_zgloszenie_z_eli_i_data() -> None:
    dane = _zloty_json("eli-changes-acts-since.json")
    dane["items"][0]["references"]["Akty zmienione"] = [{"id": "DU/2004/535", "date": "2027-01-01"}]
    # totalCount zgodne z liczbą pozycji: bez ostrzeżenia o obcięciu próbki.
    dane["totalCount"] = len(dane["items"])
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), zmiany_eli_z_probki(dane))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.zmiany) == 1
    zmiana = raport.zmiany[0]
    assert zmiana.tytul == "Przepisy: zmiana aktu pilnowanego przez program — Dz.U. 2026 poz. 1590 (DU/2026/1590)"
    assert "DU/2004/535" in zmiana.tresc
    assert "zmienia od 2027-01-01" in zmiana.tresc
    assert "`limit_zwolnienia_vat_art113`" in zmiana.tresc
    assert raport.ostrzezenia == []


def test_probka_zmian_bez_falszywych_trafien() -> None:
    """Pięć prawdziwych zmian z 3.12.2026, w tym akty notarialne, żadna nie dotyka aktów bazowych."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), _zloty("eli-changes-acts-since.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert raport.zmiany == []
    assert raport.sprawdzone == [f"zmiany ELI od {OD}: 5 zmian, żadna nie dotyka aktów bazowych"]
    # Próbka zapisana z limitem domyślnym (5 z 37), więc obcięcie jest ostrzeżeniem.
    assert len(raport.ostrzezenia) == 1 and "objęła 5 z 37" in raport.ostrzezenia[0]


def test_samoistna_zmiana_aktu_bazowego_daje_zgloszenie() -> None:
    dane = _zloty_json("eli-changes-acts-since.json")
    dane["items"][0] = {
        "ELI": "DU/1991/350",
        "displayAddress": "Dz.U. 1991 nr 80 poz. 350",
        "title": "Ustawa o podatku dochodowym od osób fizycznych",
        "status": "obowiązujący",
        "references": {},
    }
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), zmiany_eli_z_probki(dane))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert len(raport.zmiany) == 1
    assert "(DU/1991/350)" in raport.zmiany[0].tytul
    assert "ustawa o podatku dochodowym od osób fizycznych" in raport.zmiany[0].tresc


def test_status_poza_zgloszeniowym_pomija_akt_zmieniajacy() -> None:
    dane = _zloty_json("eli-changes-acts-since.json")
    dane["items"][0]["references"]["Akty zmienione"] = [{"id": "DU/2004/535", "date": "2027-01-01"}]
    dane["items"][0]["status"] = "akt objęty tekstem jednolitym"
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.adres_zmian(OD), zmiany_eli_z_probki(dane))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_zmiany_eli(raport, zrodla, od=OD)
    assert raport.zmiany == []
    # Wpis o pominięciu i podsumowanie biegu (żadna zmiana nie dotyka aktów bazowych).
    assert len(raport.sprawdzone) == 2
    assert "pominięto" in raport.sprawdzone[0] and "akt objęty tekstem jednolitym" in raport.sprawdzone[0]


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
    # Wejście w życie 2027-01-01 i podstawa z próbki szczegółów.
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


# --- Kanały RSS ---


def test_gus_filtr_fraz_na_probce() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, _zloty("gus-komunikaty-rss.xml"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS komunikaty i obwieszczenia", frazy=sprawdz_przepisy.SLOWA_GUS)
    tytuly = [z.tytul for z in raport.zmiany]
    assert len(tytuly) == 4, tytuly
    assert "Obwieszczenie w sprawie przeciętnego miesięcznego wynagrodzenia w sektorze przedsiębiorstw w październiku 2026 r." in tytuly[0]
    assert any("przeciętnego wynagrodzenia w trzecim kwartale" in tytul for tytul in tytuly)
    assert not any("ceny 1m2" in tytul for tytul in tytuly)
    assert not any("województwach" in tytul for tytul in tytuly)
    assert not any("budowlano" in tytul for tytul in tytuly)
    assert raport.ostrzezenia == []


def test_zus_kanaly_bez_falszywych_trafien_a_trafienie_syntetyczne() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[0][0], _zloty("zus-aktualnosci-rss.xml"))
    zrodla.dodaj(sprawdz_przepisy.ADRESY_RSS_ZUS[1][0], _zloty("zus-komunikaty-techniczne-rss.xml"))
    raport = _czujka.Raport()
    for adres, nazwa in sprawdz_przepisy.ADRESY_RSS_ZUS[:2]:
        sprawdz_przepisy.sprawdz_rss(raport, zrodla, adres=adres, nazwa=f"ZUS {nazwa}", frazy=sprawdz_przepisy.SLOWA_ZUS)
    assert raport.zmiany == []
    assert len(raport.sprawdzone) == 2 and all("żadna nie pasuje" in w for w in raport.sprawdzone)
    # Roczny komunikat ZUS o wskaźnikach przechodzi filtr.
    zrodla_fikcyjny = FikcyjneZrodla()
    zrodla_fikcyjny.dodaj(
        sprawdz_przepisy.ADRESY_RSS_ZUS[0][0],
        kanal_rss("Wskaźniki i kwoty używane w ubezpieczeniach społecznych w 2027 r.", "Wakacje składkowe — zmiana formularza RWS"),
    )
    raport_fikcyjny = _czujka.Raport()
    sprawdz_przepisy.sprawdz_rss(
        raport_fikcyjny, zrodla_fikcyjny, adres=sprawdz_przepisy.ADRESY_RSS_ZUS[0][0], nazwa="ZUS aktualności", frazy=sprawdz_przepisy.SLOWA_ZUS
    )
    assert [z.tytul for z in raport_fikcyjny.zmiany] == ["Przepisy (ZUS aktualności): Wskaźniki i kwoty używane w ubezpieczeniach społecznych w 2027 r."]


def test_rss_w_zlym_ukladzie_daje_ostrzezenie() -> None:
    raport = _czujka.Raport()
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, b"<rss version=\"2.0\"><channel><title>t</title><item><title>x</title></rss>")
    sprawdz_przepisy.sprawdz_rss(raport, zrodla, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS", frazy=sprawdz_przepisy.SLOWA_GUS)
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie jest poprawnym XML" in raport.ostrzezenia[0]
    raport_bez_kanalu = _czujka.Raport()
    zrodla_bez_kanalu = FikcyjneZrodla()
    zrodla_bez_kanalu.dodaj(sprawdz_przepisy.ADRES_RSS_GUS, b"<rss version=\"2.0\"></rss>")
    sprawdz_przepisy.sprawdz_rss(raport_bez_kanalu, zrodla_bez_kanalu, adres=sprawdz_przepisy.ADRES_RSS_GUS, nazwa="GUS", frazy=sprawdz_przepisy.SLOWA_GUS)
    assert raport_bez_kanalu.zmiany == []
    assert len(raport_bez_kanalu.ostrzezenia) == 1 and "nie ma elementu `channel`" in raport_bez_kanalu.ostrzezenia[0]


# --- Wydania KSeF ---


def test_nowe_wydanie_ksef_daje_zgloszenie(bez_tokenu: None) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla)
    assert [z.tytul for z in raport.zmiany] == ["Przepisy KSeF: nowe wydanie API 2.11.0"]
    assert "2026-12-02T14:30:32Z" in raport.zmiany[0].tresc
    assert "https://github.com/CIRFMF/ksef-api/releases/tag/2.11.0" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []


def test_wydania_bez_znanego_tagu_daja_ostrzezenie(bez_tokenu: None) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla, znane=frozenset({"9.9.9"}))
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie zawiera żadnego znanego wydania" in raport.ostrzezenia[0]


def test_token_github_idzie_w_naglowku_wydani(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fikcyjny-token")
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_przepisy.ADRES_RELEASEY_KSEF, _zloty("ksef-api-releases.json"))
    raport = _czujka.Raport()
    sprawdz_przepisy.sprawdz_releases_ksef(raport, zrodla)
    # Próbka wydań ma nowe 2.11.0, więc przy poprawnym nagłówku jest jedno zgłoszenie.
    assert len(raport.zmiany) == 1 and raport.ostrzezenia == []
    assert zrodla.naglowki[0] is not None and zrodla.naglowki[0]["Authorization"] == "Bearer fikcyjny-token"


# --- Akty bazowe: pokrycie weryfikacją ELI ---


def test_akty_bazowe_pokryte_weryfikacja_z_api_eli() -> None:
    """Każdy akt bazowy z listy skryptu ma identyfikator potwierdzony zapytaniem z 7.12.2026."""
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
    """Pełny bieg: 7 zmian (2 z ELI, 4 z GUS, 1 wydanie KSeF), zero ostrzeżeń, kod wyjścia 0."""
    zrodla = zrodla_zlote()
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", zrodla)
    assert sprawdz_przepisy.main(["--od", OD]) == 0
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD)
    assert raport.ostrzezenia == []
    assert len(raport.zmiany) == 7, [z.tytul for z in raport.zmiany]
    assert sum(z.zrodlo == "ELI Sejmu: zmiany aktów" for z in raport.zmiany) == 0
    assert sum(z.zrodlo == "ELI Sejmu: wyszukiwanie po tytułach" for z in raport.zmiany) == 2
    assert sum(z.zrodlo == "RSS: GUS komunikaty i obwieszczenia" for z in raport.zmiany) == 4
    assert sum(z.zrodlo == "GitHub: CIRFMF/ksef-api (wydania)" for z in raport.zmiany) == 1


def test_niedostepny_kanal_ostrzezenie_a_pozostale_zgloszenia_utworzone() -> None:
    zrodla = zrodla_zlote()
    zrodla.bez(sprawdz_przepisy.ADRES_RSS_GUS)
    raport = sprawdz_przepisy.sprawdz(zrodla, od=OD)
    assert len(raport.ostrzezenia) == 1 and "pominięto kanał GUS" in raport.ostrzezenia[0]
    assert len(raport.zmiany) == 3
    gh = FikcyjnyGh(otwarte=[])
    utworzone = _czujka.zglos(raport, gh, etykieta="przepisy")
    assert len(utworzone) == 3
    assert gh.wywolania[-1][:2] == ("issue", "create")


def test_main_zwraca_jeden_gdy_zrodla_niedostepne(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bieg bez sprawnego źródła nie może być zielony, choć zgłoszeń też brak."""
    monkeypatch.setattr(sprawdz_przepisy, "pobierz", FikcyjneZrodla())
    assert sprawdz_przepisy.main(["--od", OD]) == 1
