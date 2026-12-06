"""Testy czujki OpenAPI KSeF (`scripts/sprawdz_ksef_openapi.py`) na fikcyjnej specyfikacji.

Czujka porównuje część strukturalną dokumentu (ścieżki, operacje, schematy) ze
zapisanymi skrótami. Każdy test podstawia własny pobieracz, więc nic nie wychodzi
do sieci. Liczby w asercjach policzone ręcznie z fikcyjnej specyfikacji.
"""

from __future__ import annotations

import copy
import dataclasses
import importlib.util
import json
import re
import subprocess
import sys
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


skrypty = _zaladuj("sprawdz_ksef_openapi")

BUILD_A = "9.9.9-te-0000.1+0000000000000000000000000000000000000000"
BUILD_B = "9.9.10-te-0000.2+0000000000000000000000000000000000000001"

SCIEZKI_A = {
    "/auth/sessions": {
        "get": {
            "tags": ["Sesje"],
            "summary": "Pobranie listy sesji",
            "description": "Zwraca listę sesji.",
            "responses": {"200": {"description": "OK", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Sesja"}}}}},
        }
    },
    "/invoices": {
        "parameters": [{"name": "x-continuation-token", "in": "header", "schema": {"type": "string"}, "description": "Kontynuacja"}],
        "post": {
            "summary": "Wysyłka",
            "description": "Wysyła fakturę.",
            "requestBody": {"content": {"application/xml": {"schema": {"type": "string", "format": "binary"}}}},
            "responses": {"200": {"description": "OK", "example": {"referenceNumber": "1"}}},
        },
    },
}

SCHEMY_A = {
    "Sesja": {"type": "object", "properties": {"referenceNumber": {"type": "string"}}, "required": ["referenceNumber"]},
    "Stary": {"type": "string", "enum": ["a", "b"]},
    "Znika": {"type": "integer"},
}

SCIEZKI_B = {
    "/invoices": {
        "parameters": [{"name": "x-continuation-token", "in": "header", "schema": {"type": "string"}}],
        "post": {
            "summary": "Wysyłka",
            "description": "Wysyła fakturę. Opis może się zmieniać.",
            "requestBody": {"content": {"application/xml": {"schema": {"type": "string"}}}},
            "responses": {"200": {"description": "OK"}},
        },
    },
    "/invoices/rev2": {
        "post": {"summary": "Wysyłka rewizji", "responses": {"200": {"description": "OK"}}},
        "get": {"summary": "Pobranie rewizji", "responses": {"200": {"description": "OK"}}},
    },
}

SCHEMY_B = {
    "Sesja": {"type": "object", "properties": {"referenceNumber": {"type": "string"}}, "required": ["referenceNumber"]},
    "Stary": {"type": "string", "enum": ["a", "b", "c"]},
    "Nowy": {"type": "boolean"},
}


def specyfikacja(build: str = BUILD_A, sciezki: dict | None = None, schemy: dict | None = None) -> dict:
    """Fikcyjny dokument; domyślne ścieżki i schematy w głębokiej kopii, żeby zmiana w jednym teście nie sączyła się do innego."""
    return {
        "openapi": "3.0.4",
        "info": {"title": "Fikcyjne API", "version": "v2", "description": f"**Wersja API:** 9.9 (build {build})<br>\n**Klucze publiczne**: fikcyjne\n"},
        "servers": [{"url": "https://api.fikcyjne.example/v2", "description": "Środowisko FIKCYJNE"}],
        "paths": sciezki if sciezki is not None else copy.deepcopy(SCIEZKI_A),
        "components": {
            "schemas": schemy if schemy is not None else copy.deepcopy(SCHEMY_A),
            "securitySchemes": {"Bearer": {"type": "http", "scheme": "bearer"}},
        },
        "tags": [{"name": "Sesje", "description": "Opis znacznika"}],
        "x-tagGroups": [{"name": "Grupa", "tags": ["Sesje"]}],
    }


class FikcyjneZrodla:
    def __init__(self, odpowiedzi: dict[str, bytes]) -> None:
        self.odpowiedzi = odpowiedzi
        self.odebrane: list[str] = []

    def __call__(self, adres: str, naglowki: dict[str, str] | None = None) -> bytes:
        self.odebrane.append(adres)
        if adres not in self.odpowiedzi:
            raise _czujka.BladZrodla(f"nie udało się pobrać {adres}: brak odpowiedzi")
        return self.odpowiedzi[adres]


def json_bajty(spec: dict) -> bytes:
    return json.dumps(spec, ensure_ascii=False, indent=3).encode("utf-8")


# --- Normalizacja i skróty ---


def test_proza_przyklad_i_numer_buildu_nie_zmieniaja_skrotu() -> None:
    zmieniona_opisowo = specyfikacja(build=BUILD_B)
    zmieniona_opisowo["paths"]["/auth/sessions"]["get"]["summary"] = "Inne podsumowanie"
    zmieniona_opisowo["paths"]["/invoices"]["post"]["description"] = "Przepisany opis"
    zmieniana_przyklady = specyfikacja()
    zmieniana_przyklady["paths"]["/invoices"]["post"]["responses"]["200"]["example"] = {"inny": "przykład"}
    zmieniana_przyklady["components"]["schemas"]["Sesja"]["description"] = "Opis pola"
    zmieniana_przyklady["servers"][0]["url"] = "https://inny.fikcyjne.example/v2"
    zmieniana_przyklady["tags"][0]["description"] = "Inny opis znacznika"
    wzorzec = skrypty.mapa_skrotow(specyfikacja())
    assert skrypty.mapa_skrotow(zmieniona_opisowo) == wzorzec
    assert skrypty.mapa_skrotow(zmieniana_przyklady) == wzorzec


def test_mapa_skrotow_mieści_operacje_ze_sciezka_i_schematy() -> None:
    mapa = skrypty.mapa_skrotow(specyfikacja(), wersja="9.9")
    assert set(mapa.zapis()) == {"skrot", "operacje", "schemy", "pozostale"}
    assert set(mapa.operacje) == {"GET /auth/sessions", "POST /invoices"}
    assert set(mapa.schemy) == {"Sesja", "Stary", "Znika"}
    assert re.fullmatch(r"[0-9a-f]{64}", mapa.skrot)
    assert all(re.fullmatch(r"[0-9a-f]{16}", s) for s in mapa.operacje.values())
    assert mapa.wersja == "9.9" and "wersja" not in mapa.zapis()


def test_zmiana_prozy_nie_wplywa_na_skrot_operacji_a_zmiana_pola_tak() -> None:
    mapa_a = skrypty.mapa_skrotow(specyfikacja())
    z_innym_opisem = specyfikacja()
    z_innym_opisem["paths"]["/invoices"]["post"]["summary"] = "Nowe podsumowanie"
    z_innym_polem = specyfikacja()
    z_innym_polem["paths"]["/invoices"]["post"]["requestBody"]["content"]["application/xml"]["schema"]["type"] = "binary"
    assert skrypty.mapa_skrotow(z_innym_opisem).operacje["POST /invoices"] == mapa_a.operacje["POST /invoices"]
    assert skrypty.mapa_skrotow(z_innym_polem).operacje["POST /invoices"] != mapa_a.operacje["POST /invoices"]


def test_pola_kontraktu_wchodza_do_skrotu_schematu() -> None:
    """`required`, `enum`, `pattern` i `nullable` zmieniają skrót, bo to one wiążą program."""
    mapa_a = skrypty.mapa_skrotow(specyfikacja())
    bez_wymogu = specyfikacja()
    del bez_wymogu["components"]["schemas"]["Sesja"]["required"]
    assert skrypty.mapa_skrotow(bez_wymogu).schemy["Sesja"] != mapa_a.schemy["Sesja"]
    z_nowym_wariantem = specyfikacja()
    z_nowym_wariantem["components"]["schemas"]["Stary"]["enum"] = ["a", "b", "c"]
    assert skrypty.mapa_skrotow(z_nowym_wariantem).schemy["Stary"] != mapa_a.schemy["Stary"]
    ze_wzorem = specyfikacja()
    ze_wzorem["components"]["schemas"]["Sesja"]["properties"]["referenceNumber"]["pattern"] = "[0-9]+"
    assert skrypty.mapa_skrotow(ze_wzorem).schemy["Sesja"] != mapa_a.schemy["Sesja"]
    z_nulowalnym = specyfikacja()
    z_nulowalnym["components"]["schemas"]["Sesja"]["properties"]["referenceNumber"]["nullable"] = True
    assert skrypty.mapa_skrotow(z_nulowalnym).schemy["Sesja"] != mapa_a.schemy["Sesja"]


def test_pole_o_nazwie_description_wchodzi_do_skrotu_schematu() -> None:
    """Napisy prozy wewnątrz mapy `properties` to nazwy pól: zmiana kontraktu takiego pola zmienia skrót."""
    def z_polem(pole: dict) -> dict:
        spec = specyfikacja()
        spec["components"]["schemas"]["Sesja"]["properties"]["description"] = pole
        return spec

    mapa = skrypty.mapa_skrotow(z_polem({"type": "string", "maxLength": 256, "minLength": 5})).schemy["Sesja"]
    z_innym_typem = skrypty.mapa_skrotow(z_polem({"type": "integer", "maxLength": 256, "minLength": 5})).schemy["Sesja"]
    z_inna_granica = skrypty.mapa_skrotow(z_polem({"type": "string", "maxLength": 128, "minLength": 5})).schemy["Sesja"]
    z_nulowalnym = skrypty.mapa_skrotow(z_polem({"type": "string", "maxLength": 256, "minLength": 5, "nullable": True})).schemy["Sesja"]
    assert z_innym_typem != mapa
    assert z_inna_granica != mapa
    assert z_nulowalnym != mapa


def test_proza_wewnatrz_pola_o_nazwie_description_nadal_nie_zmienia_skrotu() -> None:
    """Pole o nazwie `description` jest kontraktem, ale jego własny opis pozostaje prozą."""
    def z_polem(pole: dict) -> dict:
        spec = specyfikacja()
        spec["components"]["schemas"]["Sesja"]["properties"]["description"] = pole
        return spec

    mapa = skrypty.mapa_skrotow(z_polem({"type": "string", "maxLength": 256})).schemy["Sesja"]
    z_opisem = skrypty.mapa_skrotow(z_polem({"type": "string", "maxLength": 256, "description": "Opis pola", "example": "przykład"})).schemy["Sesja"]
    assert z_opisem == mapa
    mapa_zagniezdzony = skrypty.mapa_skrotow(z_polem({"type": "object", "properties": {"nazwa": {"type": "string", "maxLength": 5}}})).schemy["Sesja"]
    z_proza_zagniezdzona = skrypty.mapa_skrotow(
        z_polem({
            "type": "object",
            "description": "Opis grupy",
            "properties": {"nazwa": {"type": "string", "maxLength": 5, "description": "Opis nazwy"}},
        })
    ).schemy["Sesja"]
    assert z_proza_zagniezdzona == mapa_zagniezdzony


def test_parametry_poziomu_sciezki_wchodza_do_skrotu_kazdej_operacji() -> None:
    mapa_a = skrypty.mapa_skrotow(specyfikacja())
    z_innym_parametrem = specyfikacja()
    z_innym_parametrem["paths"]["/invoices"]["parameters"][0]["name"] = "x-inny"
    assert skrypty.mapa_skrotow(z_innym_parametrem).operacje["POST /invoices"] != mapa_a.operacje["POST /invoices"]


def test_wersja_api_czyta_build_z_opisu() -> None:
    assert skrypty.wersja_api(specyfikacja(build=BUILD_B)) == f"9.9 (build {BUILD_B})"
    assert skrypty.wersja_api({"paths": {}}) == "nieznana"


# --- Różnice ---


def test_roznica_wymienia_sciezki_operacje_i_schematy() -> None:
    linie = skrypty.roznica(skrypty.mapa_skrotow(specyfikacja()), skrypty.mapa_skrotow(specyfikacja(build=BUILD_B, sciezki=SCIEZKI_B, schemy=SCHEMY_B)))
    assert linie == [
        "- nowa ścieżka: /invoices/rev2 (GET, POST)",
        "- usunięta ścieżka: /auth/sessions (GET)",
        "- zmienione operacje: POST /invoices",
        "- nowe schematy: Nowy",
        "- usunięte schematy: Znika",
        "- zmienione schematy: Stary",
    ]


def test_roznica_tej_samej_mapy_jest_pusta_a_bez_linii_mowi_o_polu_poza_mapa() -> None:
    mapa = skrypty.mapa_skrotow(specyfikacja())
    assert skrypty.roznica(mapa, mapa) == []
    z_innym_bearer = specyfikacja()
    z_innym_bearer["components"]["securitySchemes"]["Bearer"]["scheme"] = "basic"
    assert skrypty.roznica(mapa, skrypty.mapa_skrotow(z_innym_bearer)) == [
        "- zmieniły się komponenty poza schematami (na przykład schematy bezpieczeństwa)"
    ]
    ta_sama = skrypty.MapaSkrotow("a", {}, {}, "x")
    inny_skrot = dataclasses.replace(ta_sama, skrot="b")
    assert skrypty.roznica(ta_sama, inny_skrot) == [
        "- skrót całości się zmienił przy tych samych operacjach i schematach: zmiana w polu ścieżki ani operacji nieobjętym mapą"
    ]


def test_roznica_ogranicza_dlugosc_list() -> None:
    """300 usuniętych ścieżek daje 200 wierszy i wiersz z liczbą pozostałych; 300 usuniętych schematów daje jeden wiersz z liczbą pozostałych."""
    stare = skrypty.MapaSkrotow("a", {f"GET /p{i}": "1" for i in range(300)}, {f"S{i}": "1" for i in range(300)}, "x")
    nowe = skrypty.MapaSkrotow("b", {}, {}, "x")
    linie = skrypty.roznica(stare, nowe)
    assert len(linie) == 202
    assert linie[0] == "- usunięta ścieżka: /p0 (GET)"
    assert all(w.startswith("- usunięta ścieżka: /p") for w in linie[:200])
    assert linie[200] == "- usunięta ścieżka: i kolejne 100"
    assert linie[201].startswith("- usunięte schematy (pierwsze 200 z 300): S0, S1, ") and linie[201].count(", S") == 199


# --- Porównanie z zapisanymi ---


def test_bez_zmian_zadnego_zgloszenia() -> None:
    mapa = skrypty.mapa_skrotow(specyfikacja(), wersja=f"9.9 (build {BUILD_A})")
    zapisana = skrypty.MapaSkrotow(*dataclasses.astuple(mapa)[:4])
    raport = _czujka.Raport()
    skrypty.porownaj(raport, {"test": mapa}, {"test": zapisana})
    assert raport.zmiany == [] and raport.ostrzezenia == []
    assert len(raport.sprawdzone) == 1
    assert "bez zmian struktury" in raport.sprawdzone[0] and f"wersja API 9.9 (build {BUILD_A}), 2 operacji, 3 schematów" in raport.sprawdzone[0]


def test_zmiana_daje_zgloszenie_z_roznica_i_skrotem_w_tytule() -> None:
    mapa_a = skrypty.mapa_skrotow(specyfikacja())
    mapa_b = skrypty.mapa_skrotow(specyfikacja(build=BUILD_B, sciezki=SCIEZKI_B, schemy=SCHEMY_B), wersja=f"9.9 (build {BUILD_B})")
    raport = _czujka.Raport()
    skrypty.porownaj(raport, {"prod": mapa_b}, {"prod": mapa_a})
    assert len(raport.zmiany) == 1
    zmiana = raport.zmiany[0]
    assert zmiana.tytul == f"OpenAPI KSeF (prod) zmieniona: skrót {mapa_b.skrot[:12]}"
    assert skrypty.SRODOWISKA["prod"] in zmiana.tresc
    assert f"Wersja API u źródła: 9.9 (build {BUILD_B})" in zmiana.tresc
    assert "- nowa ścieżka: /invoices/rev2 (GET, POST)" in zmiana.tresc
    assert "- zmienione schematy: Stary" in zmiana.tresc
    assert "--zapisz-skroty" in zmiana.tresc
    assert raport.ostrzezenia == []


def test_brak_zapisanych_skrotow_daje_zgloszenie() -> None:
    mapa = skrypty.mapa_skrotow(specyfikacja(), wersja="9.9")
    raport = _czujka.Raport()
    skrypty.porownaj(raport, {"test": mapa}, {})
    assert len(raport.zmiany) == 1
    assert "- brak zapisanych skrótów dla tego środowiska" in raport.zmiany[0].tresc


def test_tytul_zgloszenia_zalezy_od_skrotu_wiec_inna_zmiana_to_inne_zgloszenie() -> None:
    mapa_a = skrypty.mapa_skrotow(specyfikacja())
    mapa_b = skrypty.mapa_skrotow(specyfikacja(schemy=SCHEMY_B))
    mapa_c = skrypty.mapa_skrotow(specyfikacja(schemy=SCHEMY_A | {"Dodatkowy": {"type": "string"}}))
    tytuly = set()
    for mapa in (mapa_b, mapa_c):
        raport = _czujka.Raport()
        skrypty.porownaj(raport, {"test": mapa}, {"test": mapa_a})
        tytuly.add(raport.zmiany[0].tytul)
    assert len(tytuly) == 2


# --- Źródła niedostępne albo w innym układzie ---


def test_blad_sieci_daje_ostrzezenie_bez_zgloszenia() -> None:
    raport = _czujka.Raport()
    mapy = skrypty.pobierz_mapy(raport, FikcyjneZrodla({}))
    assert mapy == {}
    assert len(raport.ostrzezenia) == 2
    assert all("nie udało się pobrać" in o for o in raport.ostrzezenia)
    skrypty.porownaj(raport, mapy, {"test": skrypty.mapa_skrotow(specyfikacja())})
    assert raport.zmiany == []


def test_odpowiedz_niebedaca_specyfikacja_to_ostrzezenie() -> None:
    zrodla = FikcyjneZrodla({
        skrypty.SRODOWISKA["test"]: "<html><title>Koniec działania</title></html>".encode(),
        skrypty.SRODOWISKA["prod"]: b'{"message": "Not Found"}',
    })
    raport = _czujka.Raport()
    assert skrypty.pobierz_mapy(raport, zrodla) == {}
    assert len(raport.ostrzezenia) == 2
    assert "nie jest dokumentem JSON" in raport.ostrzezenia[0]
    assert "nie ma słownika `paths`" in raport.ostrzezenia[1]
    assert zrodla.odebrane == list(skrypty.SRODOWISKA.values())


def test_pobierz_mapy_obejmuje_obie_srodowiska_z_wersja() -> None:
    zrodla = FikcyjneZrodla({adres: json_bajty(specyfikacja()) for adres in skrypty.SRODOWISKA.values()})
    raport = _czujka.Raport()
    mapy = skrypty.pobierz_mapy(raport, zrodla)
    assert set(mapy) == {"test", "prod"} and raport.ostrzezenia == []
    assert mapy["test"].wersja == f"9.9 (build {BUILD_A})"
    assert mapy["test"].operacje == mapy["prod"].operacje


# --- Plik skrótów ---


def test_zapisane_skroty_pliku_sa_kompletne_dla_obu_srodowisk() -> None:
    zapisane = skrypty.wczytaj_skroty(skrypty.PLIK_SKROTOW)
    assert set(zapisane) == set(skrypty.SRODOWISKA)
    for mapa in zapisane.values():
        assert re.fullmatch(r"[0-9a-f]{64}", mapa.skrot)
        assert len(mapa.operacje) >= 60 and len(mapa.schemy) >= 250
        assert mapa.wersja == ""


def test_zapisz_skroty_i_odczyt_zwracaja_to_samo(tmp_path: Path) -> None:
    mapy = {srodowisko: skrypty.mapa_skrotow(specyfikacja(), wersja="9.9") for srodowisko in skrypty.SRODOWISKA}
    plik = tmp_path / "skroty.json"
    skrypty.zapisz_skroty(mapy, plik)
    odczytane = skrypty.wczytaj_skroty(plik)
    assert set(odczytane) == set(skrypty.SRODOWISKA)
    for srodowisko in skrypty.SRODOWISKA:
        assert odczytane[srodowisko].zapis() == mapy[srodowisko].zapis()
        assert odczytane[srodowisko].wersja == ""
    surowe = plik.read_bytes()
    assert surowe.endswith(b"\n") and b"\r" not in surowe
    assert '"wersja"' not in surowe.decode("utf-8")
    assert set(json.loads(surowe)) == {"prod", "test"}


def test_wczytaj_skroty_odrzuca_plik_bez_pol(tmp_path: Path) -> None:
    plik = tmp_path / "skroty.json"
    plik.write_text(json.dumps({"test": {"skrot": "a"}}), encoding="utf-8")
    with pytest.raises(_czujka.BladZrodla, match="nie ma pól"):
        skrypty.wczytaj_skroty(plik)
    plik.write_text(json.dumps(["test"]), encoding="utf-8")
    with pytest.raises(_czujka.BladZrodla, match="nie jest słownikiem środowisk"):
        skrypty.wczytaj_skroty(plik)
    with pytest.raises(_czujka.BladZrodla, match="nie udało się wczytać"):
        skrypty.wczytaj_skroty(tmp_path / "brak.json")


def test_main_zapisuje_skroty_a_potem_nie_zglasza_nic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    zrodla = FikcyjneZrodla({adres: json_bajty(specyfikacja()) for adres in skrypty.SRODOWISKA.values()})
    monkeypatch.setattr(skrypty, "pobierz", zrodla)
    plik = tmp_path / "skroty.json"
    wywolania: list[tuple[str, ...]] = []

    def gh(*argumenty: str) -> subprocess.CompletedProcess[str]:
        wywolania.append(argumenty)
        return subprocess.CompletedProcess(argumenty, 0, "[]", "")

    monkeypatch.setattr(skrypty, "zglos", lambda raport: _czujka.zglos(raport, gh))
    # Pierwszy bieg: pliku nie ma, więc dwa zgłoszenia o braku skrótów, a zapis tworzy plik;
    # bieg jest czerwony, bo ostrzeżenia o braku pliku skrótów oznaczają bieg bez porównania.
    assert skrypty.main(["--zglos", "--zapisz-skroty", "--skroty", str(plik)]) == 1
    assert plik.exists()
    assert [w[1] for w in wywolania] == ["list", "create", "create"]
    wyjscie = capsys.readouterr().out
    assert "zmiany: 2" in wyjscie and "nie udało się wczytać" in wyjscie
    assert set(skrypty.wczytaj_skroty(plik)) == {"test", "prod"}
    # Drugi bieg na tych samych źródłach: skróty zgodne, żadnego nowego zgłoszenia, brak
    # ostrzeżeń, więc bieg zielony.
    assert skrypty.main(["--zglos", "--skroty", str(plik)]) == 0
    assert [w[1] for w in wywolania[3:]] == ["list"]
    wyjscie = capsys.readouterr().out
    assert "zmiany: 0" in wyjscie and "ostrzeżenia: 0" in wyjscie
