"""Testy czujki wzorów (`scripts/sprawdz_wzory.py`) na fikcyjnych stronach i schematach.

Czujka ma dawać zgłoszenie wyłącznie dla zmiany u źródła: nowego wariantu
w indeksie albo innego skrótu pliku. Każdy test podstawia własny pobieracz
(słownik adres -> bajty), więc nic nie wychodzi do sieci. Liczby w asercjach
policzone ręcznie z treści fikcyjnych stron.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import subprocess
import sys
import urllib.error
from collections.abc import Iterator
from datetime import date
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


sprawdz_wzory = _zaladuj("sprawdz_wzory")


# --- Fikcyjne strony i pliki ---


def xsd(namespace: str, zawartosc: str = "<!-- fikcyjne -->") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="{namespace}">{zawartosc}</xsd:schema>'
    ).encode()


def strona_jpk_vat(*identyfikatory: str) -> bytes:
    return (
        "<html><body>"
        + "".join(f'<p><a href="http://crd.gov.pl/wzor/2030/01/05/{i}/">Struktura fikcyjna {i}</a></p>' for i in identyfikatory)
        + "</body></html>"
    ).encode()


def strona_jpk_pd(*nazwy: str) -> bytes:
    """Załączniki jak na gov.pl: nazwa w atrybucie i w spanych, ze znakiem zerowej szerokości w środku."""
    return (
        "<html><body>"
        + "".join(
            f'<a class="file-download" href="/attachment/{i:08d}-0000-4000-8000-000000000000" aria-label="Pobierz plik">'
            f"{n[:7]}&#8203;{n[7:]}<br/><span class='extension'>{n[:7]}&#8203;{n[7:]}</span><span class='details'>0.02MB</span></a>"
            for i, n in enumerate(nazwy)
        )
        + "</body></html>"
    ).encode()


def strona_zus(*wersje: str) -> bytes:
    return (
        "<html><body><p>Schemat KEDU:</p><ul>"
        + "".join(
            f'<li><a href="/documents/1/{100 + i}/Wersja+schematu+dla+specyfikacji+w+wersji+{w}.xsd/{i:08d}-0000-0000-0000-000000000000?t=1">'
            f"Wersja elektroniczna schematu KEDU dla specyfikacji w wersji {w} Plik do pobrania w wersji: XSD [92 KB] - ważny od 1 kwietnia</a></li>"
            for i, w in enumerate(wersje)
        )
        + "</ul></body></html>"
    ).encode()


def katalog_github(*nazwy: str) -> bytes:
    return json.dumps(
        [{"type": "file", "name": n, "sha": "0" * 40} for n in nazwy] + [{"type": "dir", "name": "bazowe", "sha": "0" * 40}]
    ).encode()


class FikcyjneZrodla:
    """Pobieracz z gotowymi odpowiedziami; adres bez odpowiedzi to błąd sieci."""

    def __init__(self) -> None:
        self.odpowiedzi: dict[str, bytes] = {}
        self.odebrane: list[str] = []
        self.naglowki: list[dict[str, str] | None] = []
        self.zalaczniki: dict[str, str] = {}

    def dodaj(self, adres: str, zawartosc: bytes | str) -> None:
        self.odpowiedzi[adres] = zawartosc if isinstance(zawartosc, bytes) else zawartosc.encode()

    def __call__(self, adres: str, naglowki: dict[str, str] | None = None) -> bytes:
        self.odebrane.append(adres)
        self.naglowki.append(naglowki)
        if adres not in self.odpowiedzi:
            raise _czujka.BladZrodla(f"nie udało się pobrać {adres}: brak odpowiedzi")
        return self.odpowiedzi[adres]


WZOR_CRD = "http://crd.gov.pl/wzor/2030/01/05/90001/"
DZIEDZYNOWY_CRD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2030/01/05/eD/Fikcyjne/"
UPO_URL = sprawdz_wzory.SUROWE_GITHUB + "faktury/upo/schemy/upo-v4-3.xsd"
KEDU_URL = "https://bip.zus.pl/documents/1/100/Wersja+schematu+dla+specyfikacji+w+wersji+2.27.xsd/00000000-0000-0000-0000-000000000000?t=1"

PLIK_V7M = xsd(WZOR_CRD)
PLIK_KODY = xsd(DZIEDZYNOWY_CRD)
PLIK_PKPIR = xsd("http://jpk.mf.gov.pl/wzor/2030/01/05/90002/")
PLIK_ST = xsd("http://jpk.mf.gov.pl/wzor/2030/01/05/90003/")
PLIK_UPO = xsd("http://upo.fikcyjne.example/KSeF/v9-9")
PLIK_KEDU = xsd("http://www.zus.pl/2030/KEDU_9_9")


def zrodla_spolne() -> FikcyjneZrodla:
    """Wszystkie źródła zgodne z katalogiem `katalog_spolny`."""
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_VAT, strona_jpk_vat(*sorted(sprawdz_wzory.ZNANE_ID_CRD_JPK_VAT)))
    strona_pd = strona_jpk_pd(*sorted(sprawdz_wzory.ZNANE_XSD_JPK_PD))
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_PD, strona_pd)
    zrodla.zalaczniki = sprawdz_wzory.xsd_zalaczniki(strona_pd.decode(), sprawdz_wzory.STRONA_JPK_PD)
    zrodla.dodaj(zrodla.zalaczniki["Struktura_Schemat_JPK_PKPIR(3)_v1-0.xsd"], PLIK_PKPIR)
    zrodla.dodaj(zrodla.zalaczniki["Struktura_Schemat_JPK_ST(1)_v1-2.xsd"], PLIK_ST)
    zrodla.dodaj(sprawdz_wzory.KATALOG_KSEF_DOCS + "faktury/schemy/FA", katalog_github(*sorted(sprawdz_wzory.ZNANE_SCHEMATY_FA)))
    zrodla.dodaj(sprawdz_wzory.KATALOG_KSEF_DOCS + "faktury/upo/schemy", katalog_github(*sorted(sprawdz_wzory.ZNANE_SCHEMATY_UPO)))
    zrodla.dodaj(UPO_URL, PLIK_UPO)
    zrodla.dodaj(sprawdz_wzory.STRONA_ZUS_KEDU, strona_zus("2.27"))
    zrodla.dodaj(KEDU_URL, PLIK_KEDU)
    zrodla.dodaj(WZOR_CRD + "schemat.xsd", PLIK_V7M)
    zrodla.dodaj(DZIEDZYNOWY_CRD + "KodyKrajow_v99-0E.xsd", PLIK_KODY)
    return zrodla


def katalog_spolny(tmp_path: Path) -> Path:
    katalog = tmp_path / "schemy"
    katalog.mkdir()
    (katalog / "JPK_V7M(9)_schemat.xsd").write_bytes(PLIK_V7M)
    (katalog / "KodyKrajow_v99-0E.xsd").write_bytes(PLIK_KODY)
    (katalog / "JPK_PKPiR(3).xsd").write_bytes(PLIK_PKPIR)
    (katalog / "JPK_ST(1)_v1-2.xsd").write_bytes(PLIK_ST)
    (katalog / "upo-v4-3.xsd").write_bytes(PLIK_UPO)
    (katalog / "kedu_5_7.xsd").write_bytes(PLIK_KEDU)
    (katalog / "xmldsig-core-schema.xsd").write_bytes(xsd("http://www.w3.org/2000/09/xmldsig#"))
    return katalog


@pytest.fixture
def bez_tokenu(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield


# --- Nowy wariant w indeksie ---


def test_nowy_identyfikator_crd_daje_zgloszenie(bez_tokenu: None) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_VAT, strona_jpk_vat("14090", "90001"))
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_indeks_crd_jpk_vat(raport, zrodla, znane=frozenset({"14090"}))
    assert [z.tytul for z in raport.zmiany] == ["Wzory MF: nowe identyfikatory CRD w „Struktury JPK”: 90001"]
    assert "http://crd.gov.pl/wzor/2030/01/05/90001/" in raport.zmiany[0].tresc
    assert "Struktura fikcyjna 90001" in raport.zmiany[0].tresc
    assert raport.ostrzezenia == []
    assert raport.sprawdzone == []


def test_bez_nowego_identyfikatora_zgloszenia_nie_ma() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_VAT, strona_jpk_vat("14090", "14089"))
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_indeks_crd_jpk_vat(raport, zrodla, znane=frozenset({"14090", "14089"}))
    assert raport.zmiany == []
    assert raport.ostrzezenia == []
    assert len(raport.sprawdzone) == 1 and "bez zmian (2)" in raport.sprawdzone[0]


def test_nowy_zalacznik_jpk_pd_daje_zgloszenie_i_adresy_zalacznikow() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_PD, strona_jpk_pd("Schemat_JPK_KR_PD(1)_v1-1.xsd", "Struktura_Schemat_JPK_PKPIR(4)_v1-0.xsd"))
    raport = _czujka.Raport()
    zalaczniki = sprawdz_wzory.sprawdz_indeks_jpk_pd(raport, zrodla, znane=frozenset({"Schemat_JPK_KR_PD(1)_v1-1.xsd"}))
    assert [z.tytul for z in raport.zmiany] == [
        "Wzory MF: nowe załączniki XSD w „Struktury JPK w podatkach dochodowych”: Struktura_Schemat_JPK_PKPIR(4)_v1-0.xsd"
    ]
    assert zalaczniki == {
        "Schemat_JPK_KR_PD(1)_v1-1.xsd": "https://www.gov.pl/attachment/00000000-0000-4000-8000-000000000000",
        "Struktura_Schemat_JPK_PKPIR(4)_v1-0.xsd": "https://www.gov.pl/attachment/00000001-0000-4000-8000-000000000000",
    }
    assert "https://www.gov.pl/attachment/00000001-0000-4000-8000-000000000000" in raport.zmiany[0].tresc


def test_nowy_schemat_fa_w_katalogu_dokumentacji_daje_zgloszenie(bez_tokenu: None) -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.KATALOG_KSEF_DOCS + "faktury/schemy/FA", katalog_github("schemat_FA(3)_v1-0E.xsd", "schemat_FA(4)_v1-0E.xsd"))
    raport = _czujka.Raport()
    adresy = sprawdz_wzory.sprawdz_indeks_ksef_docs(raport, zrodla, "faktury/schemy/FA", frozenset({"schemat_FA(3)_v1-0E.xsd"}), "faktur FA")
    assert [z.tytul for z in raport.zmiany] == ["Wzory KSeF: nowe schematy faktur FA: schemat_FA(4)_v1-0E.xsd"]
    assert set(adresy.values()) == {
        sprawdz_wzory.SUROWE_GITHUB + "faktury/schemy/FA/schemat_FA(3)_v1-0E.xsd",
        sprawdz_wzory.SUROWE_GITHUB + "faktury/schemy/FA/schemat_FA(4)_v1-0E.xsd",
    }
    assert zrodla.naglowki[0] is not None and zrodla.naglowki[0]["Accept"] == "application/vnd.github+json"
    assert "Authorization" not in zrodla.naglowki[0]


def test_token_github_idzie_w_naglowku_listowania(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fikcyjny-token")
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.KATALOG_KSEF_DOCS + "faktury/upo/schemy", katalog_github("upo-v4-3.xsd"))
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_indeks_ksef_docs(raport, zrodla, "faktury/upo/schemy", frozenset({"upo-v4-3.xsd"}), "UPO")
    assert raport.zmiany == [] and raport.ostrzezenia == []
    assert zrodla.naglowki[0] is not None and zrodla.naglowki[0]["Authorization"] == "Bearer fikcyjny-token"


def test_nowa_wersja_kedu_daje_zgloszenie_a_starsza_nie() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_ZUS_KEDU, strona_zus("2.27", "2.28"))
    raport = _czujka.Raport()
    wersje = sprawdz_wzory.sprawdz_indeks_zus(raport, zrodla)
    assert [z.tytul for z in raport.zmiany] == ["Wzory ZUS: nowa wersja schematu KEDU: 2.28"]
    assert set(wersje) == {"2.27", "2.28"}
    assert "wersji+2.28.xsd" in raport.zmiany[0].tresc
    assert "Wersja programu: 2.27" in raport.zmiany[0].tresc

    zrodla_starszych = FikcyjneZrodla()
    zrodla_starszych.dodaj(sprawdz_wzory.STRONA_ZUS_KEDU, strona_zus("2.26", "2.27"))
    raport_starszych = _czujka.Raport()
    sprawdz_wzory.sprawdz_indeks_zus(raport_starszych, zrodla_starszych)
    assert raport_starszych.zmiany == []
    assert len(raport_starszych.sprawdzone) == 1


def test_wersje_porownuje_liczby_nie_alfabetycznie() -> None:
    assert sprawdz_wzory.nowsze_wersje(["2.100", "2.99", "2.27", "3.0"], "2.27") == ["2.99", "2.100", "3.0"]


# --- Skróty plików ---


def test_zmieniony_skrot_pliku_crd_daje_zgloszenie_z_dwoma_skrotami(tmp_path: Path) -> None:
    katalog = katalog_spolny(tmp_path)
    zrodla = zrodla_spolne()
    zrodla.dodaj(WZOR_CRD + "schemat.xsd", xsd(WZOR_CRD, "<!-- zmienione u źródła -->"))
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_skroty(raport, zrodla, (katalog,), zrodla.zalaczniki, {sprawdz_wzory.ZNANA_WERSJA_KEDU: KEDU_URL})
    assert len(raport.zmiany) == 1
    zmiana = raport.zmiany[0]
    assert zmiana.tytul.startswith("Wzory: plik JPK_V7M(9)_schemat.xsd różni się od źródła (skrót źródła ")
    assert _czujka.sha256(PLIK_V7M) in zmiana.tresc
    assert _czujka.sha256(xsd(WZOR_CRD, "<!-- zmienione u źródła -->")) in zmiana.tresc
    assert WZOR_CRD + "schemat.xsd" in zmiana.tresc
    assert raport.ostrzezenia == []


def test_odpowiedz_niebedaca_xsd_to_ostrzezenie_nie_zmiana(tmp_path: Path) -> None:
    katalog = katalog_spolny(tmp_path)
    zrodla = zrodla_spolne()
    zrodla.dodaj(WZOR_CRD + "schemat.xsd", b"<html><head><title>Nieprawidlowy adres</title></head></html>")
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_skroty(raport, zrodla, (katalog,), zrodla.zalaczniki, {sprawdz_wzory.ZNANA_WERSJA_KEDU: KEDU_URL})
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 1 and "nie jest schemą XSD" in raport.ostrzezenia[0]


def test_plik_bez_adresu_jest_pomijany_z_powodem(tmp_path: Path) -> None:
    katalog = tmp_path / "schemy"
    katalog.mkdir()
    (katalog / "xmldsig-core-schema.xsd").write_bytes(xsd("http://www.w3.org/2000/09/xmldsig#"))
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_skroty(raport, FikcyjneZrodla(), (katalog,), {}, {})
    assert raport.zmiany == [] and raport.ostrzezenia == []
    assert len(raport.sprawdzone) == 1 and raport.sprawdzone[0].startswith("xmldsig-core-schema.xsd: bez porównania (")


def test_adres_crd_wychodzi_z_namespace() -> None:
    assert sprawdz_wzory.adres_crd("X.xsd", WZOR_CRD) == WZOR_CRD + "schemat.xsd"
    assert sprawdz_wzory.adres_crd("Kody.xsd", DZIEDZYNOWY_CRD) == DZIEDZYNOWY_CRD + "Kody.xsd"
    assert sprawdz_wzory.adres_crd("X.xsd", "http://jpk.mf.gov.pl/wzor/2030/01/05/90002/") is None
    assert sprawdz_wzory.adres_crd("X.xsd", "https://crd.gov.pl/wzor/2030/01/05/90001/") is None


def test_plik_bez_zrodla_to_blad_konfiguracji(tmp_path: Path) -> None:
    katalog = tmp_path / "schemy"
    katalog.mkdir()
    (katalog / "Obcy.xsd").write_bytes(xsd("http://obcy.example/"))
    with pytest.raises(sprawdz_wzory.BladKonfiguracji, match="Obcy.xsd"):
        sprawdz_wzory.zrodlo_pliku("Obcy.xsd", "http://obcy.example/", {}, {})


def test_kazdy_xsd_katalogu_programu_ma_zrodlo() -> None:
    pliki = sprawdz_wzory.pliki_schematow(sprawdz_wzory.katalogi(sprawdz_wzory.KORZEN_ZRODEL))
    zalaczniki = {z.nazwa: "https://www.gov.pl/attachment/fikcyjny" for z in sprawdz_wzory.ZRODLA_JAWNE.values() if isinstance(z, sprawdz_wzory.ZalacznikStrony)}
    assert len(pliki) >= 45
    zrodla_jawne = set(sprawdz_wzory.ZRODLA_JAWNE) | set(sprawdz_wzory.BEZ_ADRESU)
    assert not zrodla_jawne - set(pliki), "wpisy o plikach, których nie ma w katalogach"
    for nazwa, plik in pliki.items():
        zrodlo = sprawdz_wzory.zrodlo_pliku(nazwa, sprawdz_wzory.target_namespace(plik.read_bytes()), zalaczniki, {sprawdz_wzory.ZNANA_WERSJA_KEDU: "https://bip.zus.pl/fikcyjny"})
        assert zrodlo is not None or nazwa in sprawdz_wzory.BEZ_ADRESU
    assert [nazwa for nazwa in sorted(pliki) if nazwa in sprawdz_wzory.BEZ_ADRESU] == ["xmldsig-core-schema.xsd"]


def test_kazdy_lokalny_xsd_ze_zrodlem_przechodzi_kontrole_schematu() -> None:
    """Prawdziwy plik z CRD, którego korzeń to `<schema` bez prefiksu (CountryCode.xsd), nie może być odrzucany
    jako odpowiedź bez schematu: inaczej każdy bieg czujki zgłasza awarię źródła."""
    for nazwa, plik in sorted(sprawdz_wzory.pliki_schematow(sprawdz_wzory.katalogi(sprawdz_wzory.KORZEN_ZRODEL)).items()):
        if nazwa in sprawdz_wzory.BEZ_ADRESU:
            continue
        assert sprawdz_wzory.wyglada_jako_xsd(plik.read_bytes()), nazwa


def test_korzen_schematu_z_domyslna_przestrzenia_jest_schema() -> None:
    schema = b'<?xml version="1.0" encoding="utf-8"?>\n<schema xmlns="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:x">'
    strona = b'<?xml version="1.0"?>\n<html><head><title>Nieprawidlowy adres</title></head></html>'
    assert sprawdz_wzory.wyglada_jako_xsd(schema)
    assert not sprawdz_wzory.wyglada_jako_xsd(strona)


# --- Katalogi schematów: stary w core i katalogi modułów ---

WZOR_MODULU = "http://crd.gov.pl/wzor/2030/01/05/90004/"


def _korzen_z_katalogami(tmp_path: Path, *, stary: bool, nowy: bool) -> tuple[Path, Path, Path]:
    """Korzeń `src` z katalogiem starym i modułowym; zwraca korzeń, stary i nowy katalog."""
    korzen = tmp_path / "src"
    katalog_stary = korzen / "eliczydlo" / "core" / "schematy_xsd"
    katalog_nowy = korzen / "eliczydlo" / "moduly" / "fikcyjny" / "schematy"
    if stary:
        katalog_stary.mkdir(parents=True)
    if nowy:
        katalog_nowy.mkdir(parents=True)
    return korzen, katalog_stary, katalog_nowy


def test_sprawdzone_sa_stary_katalog_i_katalog_modulu(tmp_path: Path) -> None:
    korzen, stary, nowy = _korzen_z_katalogami(tmp_path, stary=True, nowy=True)
    (stary / "Stary.xsd").write_bytes(xsd(WZOR_CRD))
    (nowy / "Nowy.xsd").write_bytes(xsd(WZOR_MODULU))
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(WZOR_CRD + "schemat.xsd", xsd(WZOR_CRD))
    zrodla.dodaj(WZOR_MODULU + "schemat.xsd", xsd(WZOR_MODULU))
    assert sprawdz_wzory.katalogi(korzen) == (stary, nowy)
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_skroty(raport, zrodla, sprawdz_wzory.katalogi(korzen), {}, {})
    assert raport.zmiany == [] and raport.ostrzezenia == []
    assert [wpis.split(":")[0] for wpis in raport.sprawdzone] == ["Nowy.xsd", "Stary.xsd"]


def test_bez_starego_katalogu_sprawdzone_sa_tylko_nowe(tmp_path: Path) -> None:
    korzen, _, nowy = _korzen_z_katalogami(tmp_path, stary=False, nowy=True)
    (nowy / "Nowy.xsd").write_bytes(xsd(WZOR_MODULU))
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(WZOR_MODULU + "schemat.xsd", xsd(WZOR_MODULU))
    assert sprawdz_wzory.katalogi(korzen) == (nowy,)
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_skroty(raport, zrodla, sprawdz_wzory.katalogi(korzen), {}, {})
    assert len(raport.sprawdzone) == 1 and raport.sprawdzone[0].startswith("Nowy.xsd: skrót zgodny z ")


def test_ta_sama_nazwa_z_inna_suma_to_blad_z_obiema_sciezkami(tmp_path: Path) -> None:
    korzen, stary, nowy = _korzen_z_katalogami(tmp_path, stary=True, nowy=True)
    (stary / "Wspolny.xsd").write_bytes(xsd(WZOR_CRD, "<!-- stary -->"))
    (nowy / "Wspolny.xsd").write_bytes(xsd(WZOR_CRD, "<!-- nowy -->"))
    with pytest.raises(sprawdz_wzory.BladKonfiguracji) as info:
        sprawdz_wzory.pliki_schematow(sprawdz_wzory.katalogi(korzen))
    assert str(stary / "Wspolny.xsd") in str(info.value)
    assert str(nowy / "Wspolny.xsd") in str(info.value)


def test_ta_sama_nazwa_z_ta_sama_suma_to_jeden_plik(tmp_path: Path) -> None:
    korzen, stary, nowy = _korzen_z_katalogami(tmp_path, stary=True, nowy=True)
    (stary / "Wspolny.xsd").write_bytes(xsd(WZOR_CRD))
    (nowy / "Wspolny.xsd").write_bytes(xsd(WZOR_CRD))
    assert sprawdz_wzory.pliki_schematow(sprawdz_wzory.katalogi(korzen)) == {"Wspolny.xsd": stary / "Wspolny.xsd"}


def test_brak_xsd_i_brak_katalogu_to_blad(tmp_path: Path) -> None:
    pusty = tmp_path / "pusty"
    pusty.mkdir()
    with pytest.raises(sprawdz_wzory.BladKonfiguracji, match="brak plików XSD"):
        sprawdz_wzory.pliki_schematow((pusty,))
    with pytest.raises(sprawdz_wzory.BladKonfiguracji, match="nie istnieje"):
        sprawdz_wzory.pliki_schematow((tmp_path / "brak",))


# --- Błąd sieci i układ strony ---


#: Dzień poza oknem wariantów CRD, żeby testy schematów nie dostawały stałego zgłoszenia.
POZA_OKNEM = date(2030, 10, 15)


def test_blad_sieci_daje_ostrzezenie_bez_zgloszenia(tmp_path: Path) -> None:
    raport = sprawdz_wzory.sprawdz((katalog_spolny(tmp_path),), FikcyjneZrodla(), dzis=POZA_OKNEM)
    assert raport.zmiany == []
    # 5 indeksów i 6 plików ze źródłem; plik bez adresu nie jest pobierany
    assert len(raport.ostrzezenia) == 11, raport.ostrzezenia
    assert all("pominięto" in ostrzezenie for ostrzezenie in raport.ostrzezenia)
    assert all(o.count("\n") == 0 for o in raport.ostrzezenia)


def test_strona_w_innym_ukladzie_to_ostrzezenie_nie_zmiana() -> None:
    zrodla = FikcyjneZrodla()
    zrodla.dodaj(sprawdz_wzory.STRONA_JPK_VAT, b"<html><body>Strona przeniesiona</body></html>")
    zrodla.dodaj(sprawdz_wzory.KATALOG_KSEF_DOCS + "faktury/schemy/FA", b'{"message": "Not Found"}')
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_indeks_crd_jpk_vat(raport, zrodla)
    sprawdz_wzory.sprawdz_indeks_ksef_docs(raport, zrodla, "faktury/schemy/FA", sprawdz_wzory.ZNANE_SCHEMATY_FA, "faktur FA")
    assert raport.zmiany == []
    assert len(raport.ostrzezenia) == 2
    assert "nie zawiera żadnego znanego identyfikatora CRD" in raport.ostrzezenia[0]
    assert "nie zwrócił listy plików" in raport.ostrzezenia[1]


def test_pelny_bieg_bez_zmian(tmp_path: Path) -> None:
    zrodla = zrodla_spolne()
    raport = sprawdz_wzory.sprawdz((katalog_spolny(tmp_path),), zrodla, dzis=POZA_OKNEM)
    assert raport.zmiany == []
    assert raport.ostrzezenia == []
    # 5 indeksów + 6 plików ze zgodnym skrótem + 1 plik bez adresu
    assert len(raport.sprawdzone) == 12
    # 5 stron i listowań + 6 plików ze źródła
    assert len(zrodla.odebrane) == 11, zrodla.odebrane


# --- Zgłoszenia ---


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


def test_zglos_nie_dubluje_otwartego_zgloszenia_o_tym_samym_tytule() -> None:
    raport = _czujka.Raport(
        zmiany=[
            _czujka.Zmiana("A", "Tytuł pierwszy", "Treść pierwsza"),
            _czujka.Zmiana("B", "Tytuł drugi", "Treść druga"),
            _czujka.Zmiana("C", "Tytuł trzeci", "Treść trzecia"),
        ]
    )
    gh = FikcyjnyGh(otwarte=["Tytuł drugi", "Coś innego"])
    utworzone = _czujka.zglos(raport, gh)
    assert utworzone == ["Tytuł pierwszy", "Tytuł trzeci"]
    assert gh.wywolania == [
        ("issue", "list", "--state", "open", "--limit", "1000", "--json", "number,title"),
        ("issue", "create", "--label", "wzory-mf", "--title", "Tytuł pierwszy", "--body", "Treść pierwsza"),
        ("issue", "create", "--label", "wzory-mf", "--title", "Tytuł trzeci", "--body", "Treść trzecia"),
    ]
    assert raport.ostrzezenia == []
    assert sum("już otwarte" in w for w in raport.sprawdzone) == 1


def test_zglos_blad_tworzenia_jednego_nie_zatrzymuje_pozostalych() -> None:
    raport = _czujka.Raport(zmiany=[_czujka.Zmiana("A", "Jeden", "1"), _czujka.Zmiana("B", "Dwa", "2")])
    gh = FikcyjnyGh(otwarte=[], kod_tworzenia=1)
    assert _czujka.zglos(raport, gh) == []
    assert len(gh.wywolania) == 3
    assert len(raport.ostrzezenia) == 2 and all("nie utworzono" in o for o in raport.ostrzezenia)


def test_zglos_bez_polaczenia_z_github_daje_ostrzezenie() -> None:
    def gh_rozlaczony(*argumenty: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argumenty, 1, "", "gh: brak połączenia")

    raport = _czujka.Raport(zmiany=[_czujka.Zmiana("A", "Jeden", "1")])
    assert _czujka.zglos(raport, gh_rozlaczony) == []
    assert len(raport.ostrzezenia) == 1 and "gh issue list" in raport.ostrzezenia[0]


def test_wypisz_pisze_ostrzezenie_jako_adnotacje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "podsumowanie.md"))
    raport = _czujka.Raport(zmiany=[_czujka.Zmiana("Źródło", "Tytuł", "Treść")], ostrzezenia=["Pierwsza linia\n-druga linia"])
    _czujka.wypisz(raport)
    wyjscie = capsys.readouterr().out
    assert "::warning::Pierwsza linia -druga linia" in wyjscie
    assert "::warning::Pierwsza linia\n" not in wyjscie
    podsumowanie = (tmp_path / "podsumowanie.md").read_text(encoding="utf-8")
    assert "Zmiany: 1." in podsumowanie and "Tytuł" in podsumowanie


def test_main_zwraca_jeden_gdy_zrodla_sa_niedostepne(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bieg bez sprawnego źródła nie może być zielony, choć zgłoszeń też brak."""
    monkeypatch.setattr(sprawdz_wzory, "pobierz", FikcyjneZrodla())
    assert sprawdz_wzory.main(["--katalog", str(katalog_spolny(tmp_path))]) == 1


def test_main_zwraca_zero_po_pelnym_sprawdzeniu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sprawdz_wzory, "pobierz", zrodla_spolne())
    assert sprawdz_wzory.main(["--katalog", str(katalog_spolny(tmp_path))]) == 0


# --- Warianty wzorów na rok R+1 w katalogu CRD ---

TYTUL_CRD_NA_2027 = "Wzory: sprawdź w CRD warianty na rok 2027"


@pytest.mark.parametrize(
    ("dzis", "rok"),
    [
        (date(2026, 10, 15), None),
        (date(2026, 10, 31), None),
        (date(2026, 11, 1), 2027),
        (date(2026, 11, 15), 2027),
        (date(2026, 12, 31), 2027),
        (date(2027, 1, 15), 2027),
        (date(2027, 1, 31), 2027),
        (date(2027, 2, 1), None),
    ],
)
def test_okno_wariantow_crd_od_1_listopada_do_31_stycznia(dzis: date, rok: int | None) -> None:
    assert sprawdz_wzory.rok_wariantow_crd(dzis) == rok


def test_warianty_crd_daja_jedno_zgloszenie_w_oknie(tmp_path: Path) -> None:
    katalog = katalog_spolny(tmp_path)
    # Brak wszystkich źródeł (11 ostrzeżeń) nie zmienia tego, że zgłoszenie jest.
    raport = sprawdz_wzory.sprawdz((katalog,), FikcyjneZrodla(), dzis=date(2026, 11, 15))
    assert len(raport.ostrzezenia) == 11
    gh = FikcyjnyGh(otwarte=[])
    assert _czujka.zglos(raport, gh) == [TYTUL_CRD_NA_2027]

    # 15.01 tego samego okna: zgłoszenie jest otwarte, więc drugi bieg nie tworzy duplikatu.
    raport = sprawdz_wzory.sprawdz((katalog,), FikcyjneZrodla(), dzis=date(2027, 1, 15))
    assert [zmiana.tytul for zmiana in raport.zmiany] == [TYTUL_CRD_NA_2027]
    gh = FikcyjnyGh(otwarte=[TYTUL_CRD_NA_2027])
    assert _czujka.zglos(raport, gh) == []
    assert not any(wywolanie[1] == "create" for wywolanie in gh.wywolania)


def test_przed_oknem_nie_ma_zgloszenia_wariantow_crd(tmp_path: Path) -> None:
    raport = sprawdz_wzory.sprawdz((katalog_spolny(tmp_path),), FikcyjneZrodla(), dzis=date(2026, 10, 15))
    assert raport.zmiany == []
    gh = FikcyjnyGh(otwarte=[])
    assert _czujka.zglos(raport, gh) == []
    assert not any(wywolanie[1] == "create" for wywolanie in gh.wywolania)


def test_zgloszenie_wariantow_crd_wymienia_wzory_i_stawki_vat() -> None:
    raport = _czujka.Raport()
    sprawdz_wzory.sprawdz_warianty_crd(raport, date(2026, 11, 15))
    tresc = raport.zmiany[0].tresc
    assert "PIT-36, PIT-36L, PIT-28, PIT-4R, PIT-11, PIT-R, ORD-ZU, VAT-UE, VAT-UEK" in tresc
    # Wzory, które program generuje (CIT-8E, PIT-8AR, SFJMAZ, SFJMIZ), muszą być na liście ręcznej kontroli CRD.
    assert "CIT-8, CIT-8E, PIT-8AR, SFJMAZ, SFJMIZ" in tresc
    # Czujka fraz nie znajdzie obwieszczenia o stawkach, więc tekst zgłoszenia musi podawać przepis i termin.
    assert "art. 146ef ust. 2 ustawy o VAT" in tresc
    assert "do 31 października" in tresc
    assert "M.P." in tresc


# --- Prawdziwe pobieranie: błędy sieci zamieniane na BladZrodla ---


@pytest.mark.parametrize(
    "blad",
    [
        urllib.error.URLError("brak odpowiedzi"),
        urllib.error.HTTPError("https://example.invalid/dane", 503, "Usługa niedostępna", None, None),
        TimeoutError("przekroczono czas"),
        http.client.IncompleteRead(b"uciete"),
    ],
)
def test_pobierz_zamienia_blad_sieci_na_blad_zrodla(monkeypatch: pytest.MonkeyPatch, blad: BaseException) -> None:
    """Prawdziwe `_czujka.pobierz` (nie atrapa) zamienia każdy błąd `urlopen` na `BladZrodla`, z przyczyną w `__cause__`.
    Zwykły timeout gov.pl nie wywraca całego biegu nieobsłużonym wyjątkiem."""

    def urlopen_z_bledem(*_argumenty: object, **_jawne: object) -> None:
        raise blad

    monkeypatch.setattr(_czujka.urllib.request, "urlopen", urlopen_z_bledem)
    with pytest.raises(_czujka.BladZrodla, match="nie udało się pobrać") as info:
        _czujka.pobierz("https://example.invalid/dane")
    assert info.value.__cause__ is blad
