"""Czujka zmian specyfikacji OpenAPI KSeF (środowiska test i produkcyjne).

    python3 scripts/sprawdz_ksef_openapi.py [--zglos] [--zapisz-skroty]

Codziennie pobiera dokument OpenAPI obu środowisk (samo pobranie, bez
logowania) i porównuje jego część strukturalną z zapisaną w
`ksef_openapi_skroty.json`. Skrót liczony jest z `paths` i `components` bez
prozy w pozycjach dokumentacyjnych (`description`, `summary`, `example`), bo
`info.description` niesie numer buildu i zmienia się przy każdym wdrożeniu,
także bez zmiany kontraktu. Te same napisy wewnątrz map `properties` są
nazwami pól schematu, więc tam zostają: w specyfikacji KSeF kilkadziesiąt
schematów ma pole o nazwie `description`, a granice takiego pola
(`maxLength`, `nullable`) wiążą program tak samo jak pole o innej nazwie.

Plik skrótów trzyma skrót całości oraz skróty pojedynczych operacji
(`METODA /sciezka` razem z parametrami poziomu ścieżki) i schematów
(`components.schemas`). Dzięki temu zgłoszenie wymienia dokładnie to, co
się zmieniło: dodane i usunięte ścieżki, operacje i schematy oraz operacje
i schematy o zmienionej treści. Zgłoszenie o tym samym skrocie ma ten sam
tytuł, więc otwarte zgłoszenie blokuje duplikat do czasu zapisania nowych
skrótów.

Po obejrzeniu zmiany i dostosowaniu programu skróty zapisuje się
`--zapisz-skroty` i commituje razem ze zmianą programu.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _czujka import BladZrodla, Pobieracz, Raport, Zmiana, pobierz, sha256, tekst, wypisz, zglos  # noqa: E402

PLIK_SKROTOW = Path(__file__).with_name("ksef_openapi_skroty.json")

#: Dokument OpenAPI wg repozytorium dokumentacji KSeF (`srodowiska.md`): `docs/v2` każdego środowiska.
SRODOWISKA = {
    "test": "https://api-test.ksef.mf.gov.pl/docs/v2/openapi.json",
    "prod": "https://api.ksef.mf.gov.pl/docs/v2/openapi.json",
}

#: Pola dokumentacyjne: zmieniają się bez zmiany kontraktu, więc wycina je
#: `bez_prozy`. Wewnątrz map `properties` te napisy są nazwami pól schematu
#: (czujka liczy je jak resztę kontraktu), więc `bez_prozy_pol` ich tam nie wycina.
PROZA = frozenset({"description", "summary", "x-summary", "example", "examples"})

#: Maksymalna liczba pozycji różnic jednego rodzaju w zgłoszeniu.
GRANICA_POZYCJI = 200


@dataclass(frozen=True)
class MapaSkrotow:
    """Skrót całości dokumentu i skróty jego operacji oraz schematów.

    `wersja` służy komunikatom i nie jest zapisywana ani porównywana: build
    zmienia się przy każdym wdrożeniu, także bez zmiany kontraktu.
    """

    skrot: str
    operacje: dict[str, str]
    schemy: dict[str, str]
    pozostale: str
    wersja: str = ""

    def zapis(self) -> dict[str, object]:
        return {"skrot": self.skrot, "operacje": self.operacje, "schemy": self.schemy, "pozostale": self.pozostale}


def bez_prozy(wartosc: object) -> object:
    if isinstance(wartosc, dict):
        return {
            klucz: bez_prozy_pol(pole) if klucz == "properties" and isinstance(pole, dict) else bez_prozy(pole)
            for klucz, pole in wartosc.items()
            if klucz not in PROZA
        }
    if isinstance(wartosc, list):
        return [bez_prozy(element) for element in wartosc]
    return wartosc


def bez_prozy_pol(pola: dict) -> dict:
    """Wnętrze mapy `properties`: klucze to nazwy pól schematu, więc zostają; prozę wycina z samego pola."""
    return {nazwa: bez_prozy(schemat) for nazwa, schemat in pola.items()}


def znormalizuj(spec: dict) -> dict:
    """Część kontraktowa dokumentu: ścieżki i komponenty bez prozy."""
    return {"paths": bez_prozy(spec.get("paths", {})), "components": bez_prozy(spec.get("components", {}))}


def kanon(wartosc: object) -> str:
    return json.dumps(wartosc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def skrot(wartosc: object) -> str:
    return sha256(kanon(wartosc).encode("utf-8"))


def mapa_skrotow(spec: dict, wersja: str = "") -> MapaSkrotow:
    """Skrót całości oraz skróty operacji i schematów z dokumentu OpenAPI."""
    znormalizowany = znormalizuj(spec)
    sciezki = znormalizowany["paths"]
    komponenty = znormalizowany["components"]
    operacje: dict[str, str] = {}
    for sciezka, pozycja in sciezki.items():
        for metoda, operacja in pozycja.items():
            if metoda == "parameters":
                continue
            operacje[f"{metoda.upper()} {sciezka}"] = skrot({"operacja": operacja, "parametry_sciezki": pozycja.get("parameters", [])})[:16]
    schemy = {nazwa: skrot(schema)[:16] for nazwa, schema in komponenty.get("schemas", {}).items()}
    pozostale = skrot({klucz: pole for klucz, pole in komponenty.items() if klucz != "schemas"})[:16]
    return MapaSkrotow(skrot(znormalizowany), operacje, schemy, pozostale, wersja)


def wersja_api(spec: dict) -> str:
    informacja = spec.get("info")
    opis = informacja.get("description", "") if isinstance(informacja, dict) else ""
    dopasowanie = re.search(r"\*\*Wersja API:\*\*\s*([^<\n]+)", opis)
    return dopasowanie.group(1).strip() if dopasowanie else "nieznana"


def _metody(operacje: dict[str, str], sciezka: str) -> str:
    return ", ".join(sorted(klucz.split(" ", 1)[0] for klucz in operacje if klucz.endswith(" " + sciezka)))


def _ogranicz(naglowek: str, pozycje: list[str]) -> list[str]:
    if not pozycje:
        return []
    przeciecie = f" (pierwsze {GRANICA_POZYCJI} z {len(pozycje)})" if len(pozycje) > GRANICA_POZYCJI else ""
    return [f"{naglowek}{przeciecie}: " + ", ".join(pozycje[:GRANICA_POZYCJI])]


def _sciezki(naglowek: str, sciezki: list[str], operacje: dict[str, str]) -> list[str]:
    """Wiersze `- nagłówek: ścieżka (metody)` z liczbą pozostałych ponad granicę."""
    linie = [f"- {naglowek}: {sciezka} ({_metody(operacje, sciezka)})" for sciezka in sciezki[:GRANICA_POZYCJI]]
    if len(sciezki) > GRANICA_POZYCJI:
        linie.append(f"- {naglowek}: i kolejne {len(sciezki) - GRANICA_POZYCJI}")
    return linie


def roznica(stara: MapaSkrotow, nowa: MapaSkrotow) -> list[str]:
    """Opis różnicy dwóch map skrótów, po jednym wierszu na ścieżkę i na rodzaj zmiany.

    Operacje nowych i usuniętych ścieżek są wymienione przy ścieżce, więc nie
    powtarzają się na liście operacji.
    """
    stare_sciezki = {klucz.split(" ", 1)[1] for klucz in stara.operacje}
    nowe_sciezki = {klucz.split(" ", 1)[1] for klucz in nowa.operacje}
    dodane = sorted(nowe_sciezki - stare_sciezki)
    usuniete = sorted(stare_sciezki - nowe_sciezki)
    linie: list[str] = []
    linie.extend(_sciezki("nowa ścieżka", dodane, nowa.operacje))
    linie.extend(_sciezki("usunięta ścieżka", usuniete, stara.operacje))
    linie.extend("- " + wiersz for wiersz in _ogranicz("nowe operacje na istniejących ścieżkach", sorted(k for k in nowa.operacje.keys() - stara.operacje.keys() if k.split(" ", 1)[1] not in dodane)))
    linie.extend("- " + wiersz for wiersz in _ogranicz("usunięte operacje", sorted(k for k in stara.operacje.keys() - nowa.operacje.keys() if k.split(" ", 1)[1] not in usuniete)))
    zmienione = sorted(klucz for klucz in nowa.operacje.keys() & stara.operacje.keys() if nowa.operacje[klucz] != stara.operacje[klucz])
    linie.extend("- " + wiersz for wiersz in _ogranicz("zmienione operacje", zmienione))
    linie.extend("- " + wiersz for wiersz in _ogranicz("nowe schematy", sorted(nowa.schemy.keys() - stara.schemy.keys())))
    linie.extend("- " + wiersz for wiersz in _ogranicz("usunięte schematy", sorted(stara.schemy.keys() - nowa.schemy.keys())))
    zmienione_schemy = sorted(klucz for klucz in nowa.schemy.keys() & stara.schemy.keys() if nowa.schemy[klucz] != stara.schemy[klucz])
    linie.extend("- " + wiersz for wiersz in _ogranicz("zmienione schematy", zmienione_schemy))
    if stara.pozostale != nowa.pozostale:
        linie.append("- zmieniły się komponenty poza schematami (na przykład schematy bezpieczeństwa)")
    if not linie and stara.skrot != nowa.skrot:
        linie.append("- skrót całości się zmienił przy tych samych operacjach i schematach: zmiana w polu ścieżki ani operacji nieobjętym mapą")
    return linie


def pobierz_mapy(raport: Raport, pobierz: Pobieracz = pobierz) -> dict[str, MapaSkrotow]:
    """Mapy skrótów obu środowisk; środowisko niedostępne albo w innym układzie daje ostrzeżenie."""
    mapy: dict[str, MapaSkrotow] = {}
    for srodowisko, adres in SRODOWISKA.items():
        try:
            spec = json.loads(tekst(pobierz(adres)))
        except BladZrodla as blad:
            raport.ostrzezenia.append(f"pominięto środowisko {srodowisko}: {blad}")
            continue
        except ValueError as blad:
            raport.ostrzezenia.append(f"pominięto środowisko {srodowisko}: {adres} nie jest dokumentem JSON ({blad})")
            continue
        if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
            raport.ostrzezenia.append(f"pominięto środowisko {srodowisko}: {adres} nie ma słownika `paths` (układ dokumentu mógł się zmienić)")
            continue
        mapy[srodowisko] = mapa_skrotow(spec, wersja_api(spec))
    return mapy


def porownaj(raport: Raport, mapy: dict[str, MapaSkrotow], zapisane: dict[str, MapaSkrotow]) -> None:
    """Zgłasza każde środowisko, którego mapa różni się od zapisanej."""
    for srodowisko, mapa in mapy.items():
        stara = zapisane.get(srodowisko)
        if stara is not None and stara.zapis() == mapa.zapis():
            raport.sprawdzone.append(f"OpenAPI KSeF ({srodowisko}) bez zmian struktury: wersja API {mapa.wersja}, {len(mapa.operacje)} operacji, {len(mapa.schemy)} schematów")
            continue
        linie = ["- brak zapisanych skrótów dla tego środowiska"] if stara is None else roznica(stara, mapa)
        skrot_calosci = mapa.skrot[:12]
        raport.zmiany.append(
            Zmiana(
                zrodlo=f"KSeF OpenAPI ({srodowisko})",
                tytul=f"OpenAPI KSeF ({srodowisko}) zmieniona: skrót {skrot_calosci}",
                tresc=(
                    f"Specyfikacja OpenAPI środowiska {srodowisko} KSeF różni się od tej, której skróty są zapisane w repozytorium.\n\n"
                    f"Adres: {SRODOWISKA[srodowisko]}\n\n"
                    f"Wersja API u źródła: {mapa.wersja}\n\n"
                    f"Skrót struktury: {skrot_calosci}\n\n"
                    "Różnice:\n" + "\n".join(linie) + "\n\n"
                    "Co zrobić: porównać z `src/eliczydlo/ksef/` operacje, których program używa (wyszukiwanie po ścieżce), "
                    "uaktualnić program, gdy zmiana dotyczy tych operacji albo schematów, a potem zapisać nowe skróty "
                    "(`python3 src/scripts/sprawdz_ksef_openapi.py --zapisz-skroty`) i zcommitować je razem ze zmianą. "
                    "Zgłoszenie zamyka się po zapisaniu skrótów; do tego czasu czujka nie zakłada nowego."
                ),
            )
        )


def wczytaj_skroty(sciezka: Path) -> dict[str, MapaSkrotow]:
    try:
        zapisane = json.loads(sciezka.read_text(encoding="utf-8"))
    except (OSError, ValueError) as blad:
        raise BladZrodla(f"nie udało się wczytać {sciezka}: {blad}") from blad
    if not isinstance(zapisane, dict):
        raise BladZrodla(f"{sciezka} nie jest słownikiem środowisk")
    mapy: dict[str, MapaSkrotow] = {}
    for srodowisko, pozycja in zapisane.items():
        if not (
            isinstance(pozycja, dict)
            and isinstance(pozycja.get("skrot"), str)
            and isinstance(pozycja.get("pozostale"), str)
            and isinstance(pozycja.get("operacje"), dict)
            and isinstance(pozycja.get("schemy"), dict)
            and all(isinstance(wartosc, str) for wartosc in pozycja["operacje"].values())
            and all(isinstance(wartosc, str) for wartosc in pozycja["schemy"].values())
        ):
            raise BladZrodla(f"{sciezka}: środowisko {srodowisko} nie ma pól skrot, operacje, schemy i pozostale z napisami")
        mapy[srodowisko] = MapaSkrotow(pozycja["skrot"], pozycja["operacje"], pozycja["schemy"], pozycja["pozostale"])
    return mapy


def zapisz_skroty(mapy: dict[str, MapaSkrotow], sciezka: Path) -> None:
    do_zapisu = {srodowisko: mapa.zapis() for srodowisko, mapa in sorted(mapy.items())}
    sciezka.write_text(json.dumps(do_zapisu, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Czujka zmian specyfikacji OpenAPI KSeF w środowiskach test i produkcyjnym.")
    parser.add_argument("--zglos", action="store_true", help="tworzy zgłoszenia zmian bez otwartego zgłoszenia o tym tytule")
    parser.add_argument("--zapisz-skroty", action="store_true", help="zapisuje skróty pobranej specyfikacji do pliku (po obejrzeniu zmiany)")
    parser.add_argument("--skroty", type=Path, default=PLIK_SKROTOW, help="plik zapisanych skrótów")
    argumenty = parser.parse_args(argv)
    raport = Raport()
    mapy = pobierz_mapy(raport, pobierz)
    try:
        zapisane = wczytaj_skroty(argumenty.skroty)
    except BladZrodla as blad:
        raport.ostrzezenia.append(str(blad))
        zapisane = {}
    brakujace = sorted(set(SRODOWISKA) - set(zapisane))
    if brakujace:
        raport.ostrzezenia.append(f"{argumenty.skroty} nie ma skrótów dla środowisk: {', '.join(brakujace)}")
    porownaj(raport, mapy, zapisane)
    if argumenty.zglos:
        zglos(raport)
    if argumenty.zapisz_skroty:
        if set(mapy) == set(SRODOWISKA):
            zapisz_skroty(mapy, argumenty.skroty)
            raport.sprawdzone.append(f"zapisano skróty do {argumenty.skroty}")
        else:
            raport.ostrzezenia.append("nie zapisano skrótów: nie pobrano wszystkich środowisk")
    wypisz(raport)
    print(f"\nSprawdzone bez zmian: {len(raport.sprawdzone)}, ostrzeżenia: {len(raport.ostrzezenia)}, zmiany: {len(raport.zmiany)}.")
    # Ostrzeżenie znaczy, że część źródeł nie została sprawdzona, więc ślepy bieg nie może być zielony;
    # zgłoszenia pozostałych źródeł powstały wcześniej i zostają, a ostrzeżenie zostaje w logu.
    return 1 if raport.ostrzezenia else 0


if __name__ == "__main__":
    sys.exit(main())
