"""Pomiar palety kolorów i siatki odstępów w makietach nowego GUI.

    cd src && ./.venv/Scripts/python.exe scripts/palety_makiet.py

To narzędzie NICZEGO nie projektuje — dostarcza zmierzone liczby, na których
dopiero powstanie design system (kolory tokenów, skala odstępów). Zgadywanie
koloru „na oko" z podglądu obrazka jest dokładnie tym, czemu ten skrypt ma
zapobiec: histogram i licznik pikseli nie mają zdania.

## Skąd biorą się dwa progi

Makiety są renderami, więc każda krawędź (tekst, obramowanie, cień) ma pas
pikseli antyaliasingu — kolorów pośrednich między tłem a pierwszym planem,
których w prawdziwym designie NIE MA. Bez ich zwinięcia paleta „≥99%
pikseli" byłaby w większości szumem krawędzi, nie tokenami.

**Próg zwijania (`KROK_KUBELKA = 8`).** Wybrana metoda to kwantyzacja, nie
odległość euklidesowa: każdy kanał RGB jest zaokrąglany do najbliższej
wielokrotności 8 (32 poziomy/kanał zamiast 256). Uzasadnienie liczby: krok
8 daje maksymalny błąd zaokrąglenia ±4 na kanał, czyli maksymalną odległość
wewnątrz jednego „kubełka" `sqrt(3 * 4²) ≈ 6,93` w skali 0–255 (~2,7%
zakresu kanału) — to poniżej progu, przy którym różnica jest w ogóle
dostrzegalna na ekranie LCD bez lupy, a jednocześnie wystarczająco grubo,
żeby połknąć gradient antyaliasingu o szerokości 1–2 px. Zaokrąglanie do
siatki jest wybrane zamiast klastrowania po odległości euklidesowej, bo przy
setkach tysięcy unikalnych kolorów na obraz klastrowanie (np. k-means) jest
zbędnie kosztowne obliczeniowo, a siatka daje deterministyczny, powtarzalny
wynik bez losowej inicjalizacji.

**Próg percepcyjny (`PROG_PERCEPCYJNY = 24`).** Używany WYŁĄCZNIE do
wykrywania par „ten sam token narysowany dwa razy inaczej" (funkcja
`znajdz_rozjazdy`). Musi być większy niż maksymalna odległość wewnątrz
kubełka (6,93), bo inaczej żadna para różnych kubełków nigdy by się nie
zakwalifikowała. 24 w skali 0–255 na kanał (czyli krok 8 kubełka razy 3) to
różnica rzędu np. `#F5F5F7` kontra `#E9E9EE` — wciąż odczytywalna okiem jako
„prawie ten sam szary", ale już wyraźnie inna liczba w kodzie. Pary bliższe
niż to (już zwinięte do jednego kubełka) nie są rozjazdem, tylko tym samym
kolorem: są jednym wpisem w palecie. Pary dalsze niż 24 to po prostu dwa
różne kolory użyte świadomie.

## Skąd biorą się kandydaci na skalę odstępów

Profil koloru wzdłuż kolumny środkowej obrazu (x = szerokość // 2) —
sekwencja pikseli od góry do dołu. Miejsce, gdzie kolor sąsiednich pikseli
zmienia się o więcej niż `PROG_KRAWEDZI = 30` w odległości euklidesowej, jest
traktowane jako krawędź (granica sekcji, obramowanie, pasek). Różnice
pozycji Y między kolejnymi krawędziami to kandydaci na odstępy siatki —
zliczone i posortowane, najczęstsze wartości to prawdopodobnie 4/8/12/16 px
(albo inna jednostka bazowa), jeśli makiety faktycznie trzymają się siatki.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, cast

from PIL import Image

#: Korzeń repozytorium — `src/scripts/` w górę o dwa poziomy.
KATALOG_REPO = Path(__file__).resolve().parent.parent.parent

#: Katalog serii makiet — ten sam, którego dotyczy `sprawdz_makiety.py`.
KATALOG_MAKIET = KATALOG_REPO / "docs" / "prezentacja-nowego-gui-2026-08-26"

#: Domyślna ścieżka wyjścia JSON. NIE jest w `.gitignore` (sprawdzone —
# `.gitignore` blokuje tylko `*.png`, a jako katalog nie jest
#: wykluczony), więc plik wynikowy wejdzie do gita jak każdy inny tekst.
DOMYSLNY_JSON = KATALOG_MAKIET / "palety-pomiar.json"

#: Krok kwantyzacji kanału RGB przy zwijaniu kolorów — patrz docstring modułu.
KROK_KUBELKA = 8

#: Próg odległości euklidesowej RGB do wykrywania par „bliskie, ale różne".
PROG_PERCEPCYJNY = 24

#: Próg odległości euklidesowej RGB do wykrywania krawędzi w profilu kolumny.
PROG_KRAWEDZI = 30

#: Udział skumulowany, do którego zbierana jest paleta ekranu.
POKRYCIE_PALETY = 0.99

#: Minimalny udział pojedynczego koloru na ekranie, żeby liczył się jako
#: kandydat do porównań międzyekranowych. Bez tego progu para
#: „rozjazdów" porównywałaby też kolory jednopikselowych artefaktów, których
#: są tysiące i które nic nie mówią o tokenach designu.
MIN_UDZIAL_DO_PORLOWNAN = 0.001  # 0,1% pikseli ekranu


def znajdz_pliki_makiet(katalog: Path, tylko: list[str] | None) -> list[Path]:
    """Lista plików PNG do przetworzenia, posortowana po nazwie.

    `tylko` pozwala ograniczyć bieg do wskazanych nazw (szybkie sprawdzenie
    jednego ekranu) — brakujący plik jest zastrzeżeniem, nie cichym pominięciem.
    """
    if tylko:
        wynik: list[Path] = []
        for nazwa in tylko:
            sciezka = katalog / nazwa
            if not sciezka.is_file():
                raise FileNotFoundError(f"--tylko wskazuje nieistniejący plik: {sciezka}")
            wynik.append(sciezka)
        return wynik
    return sorted(katalog.glob("*.png"))


def zaokraglij_do_kroku(wartosc: int, krok: int) -> int:
    """Zaokrągla `wartosc` (0–255) do najbliższej wielokrotności `krok`."""
    return min(255, round(wartosc / krok) * krok)


def zbuduj_kubelki(obraz: Image.Image) -> dict[tuple[int, int, int], list[Any]]:
    """Grupuje piksele obrazu w kubełki kwantyzacji.

    Zwraca `{klucz_kubelka: [suma_pikseli, suma_r, suma_g, suma_b]}`, gdzie
    suma kanałów służy do policzenia centroidu (rzeczywistej średniej barwy
    pikseli, które w ten kubełek trafiły) — reprezentant kubełka to nie punkt
    siatki, tylko prawdziwy, uśredniony kolor z obrazu, żeby zgłaszany hex
    odpowiadał temu, co faktycznie narysowano.

    `Image.getcolors` wykonuje zliczanie pikseli w C (PIL), więc dla obrazu
    rzędu 1,5–3 mln pikseli jest to szybkie; pętla Python przetwarza już
    tylko listę UNIKALNYCH kolorów (rzędu dziesiątek–setek tysięcy), nie
    surowe piksele.
    """
    rgb = obraz.convert("RGB")  # odcina kanał alfa bez blendowania z tłem
    liczba_pikseli = rgb.width * rgb.height
    kolory_surowe = rgb.getcolors(maxcolors=liczba_pikseli)
    if kolory_surowe is None:
        raise RuntimeError("getcolors zwróciło None mimo maxcolors=liczba_pikseli — nie powinno się zdarzyć")
    # Typ zwrotny `Image.getcolors` w stubach Pillow dopuszcza piksel
    # pojedynczy (obraz skali szarości) albo krotkę — tu zawsze krotka
    # trzech `int`, bo `rgb` powstało z `.convert("RGB")` linijkę wyżej
    # (to jest FAKT wymuszony przez ten kod, nie zgadywanie typu).
    kolory = cast(list[tuple[int, tuple[int, int, int]]], kolory_surowe)

    kubelki: dict[tuple[int, int, int], list[Any]] = {}
    for liczba, (r, g, b) in kolory:
        klucz = (
            zaokraglij_do_kroku(r, KROK_KUBELKA),
            zaokraglij_do_kroku(g, KROK_KUBELKA),
            zaokraglij_do_kroku(b, KROK_KUBELKA),
        )
        wpis = kubelki.get(klucz)
        if wpis is None:
            kubelki[klucz] = [liczba, liczba * r, liczba * g, liczba * b]
        else:
            wpis[0] += liczba
            wpis[1] += liczba * r
            wpis[2] += liczba * g
            wpis[3] += liczba * b
    return kubelki


def centroid_hex(wpis: list[Any]) -> tuple[str, tuple[int, int, int]]:
    """Hex i RGB centroidu kubełka (średnia ważona rzeczywistych pikseli)."""
    suma_pikseli = wpis[0]
    r = round(wpis[1] / suma_pikseli)
    g = round(wpis[2] / suma_pikseli)
    b = round(wpis[3] / suma_pikseli)
    return f"#{r:02X}{g:02X}{b:02X}", (r, g, b)


def paleta_ekranu(kubelki: dict[tuple[int, int, int], list[Any]], liczba_pikseli: int) -> list[dict[str, Any]]:
    """Kolory pokrywające łącznie ≥99% pikseli ekranu, malejąco po udziale."""
    posortowane = sorted(kubelki.items(), key=lambda kv: kv[1][0], reverse=True)
    wynik: list[dict[str, Any]] = []
    skumulowane = 0
    for klucz, wpis in posortowane:
        hex_koloru, rgb = centroid_hex(wpis)
        skumulowane += wpis[0]
        wynik.append(
            {
                "hex": hex_koloru,
                "rgb": list(rgb),
                "klucz_kubelka": list(klucz),
                "piksele": wpis[0],
                "procent": round(100 * wpis[0] / liczba_pikseli, 4),
            }
        )
        if skumulowane / liczba_pikseli >= POKRYCIE_PALETY:
            break
    return wynik


def profil_kolumny_srodkowej(obraz: Image.Image) -> dict[str, Any]:
    """Krawędzie i odstępy między nimi wzdłuż kolumny x = szerokość // 2."""
    rgb = obraz.convert("RGB")
    x = rgb.width // 2
    # Jak wyżej w `zbuduj_kubelki` — `getpixel` na obrazie RGB zawsze
    # zwraca krotkę trzech `int`, stub Pillow dopuszcza szerszy typ.
    piksele = cast(
        list[tuple[int, int, int]], [rgb.getpixel((x, y)) for y in range(rgb.height)]
    )

    pozycje_krawedzi: list[int] = []
    for y in range(1, len(piksele)):
        r1, g1, b1 = piksele[y - 1]
        r2, g2, b2 = piksele[y]
        odleglosc = ((r1 - r2) ** 2 + (g1 - g2) ** 2 + (b1 - b2) ** 2) ** 0.5
        if odleglosc >= PROG_KRAWEDZI:
            pozycje_krawedzi.append(y)

    odstepy = [b - a for a, b in zip(pozycje_krawedzi, pozycje_krawedzi[1:])]
    licznik = Counter(odstepy)
    najczestsze = [
        {"odstep_px": odstep, "wystapien": ile}
        for odstep, ile in licznik.most_common(10)
    ]
    return {
        "liczba_krawedzi": len(pozycje_krawedzi),
        "najczestsze_odstepy": najczestsze,
    }


def paleta_wspolna(
    kubelki_per_ekran: dict[str, dict[tuple[int, int, int], list[Any]]],
) -> list[dict[str, Any]]:
    """Zbiorcze zestawienie kubełków przez wszystkie ekrany.

    Sortowanie malejąco po LICZBIE EKRANÓW (nie po udziale) — to jest
    odpowiedź na pytanie „co jest tłem/powierzchnią/obramowaniem/akcentem":
    kolor obecny na 30 z 34 ekranów to element wspólnej powłoki, nawet jeśli
    na pojedynczym ekranie zajmuje mało pikseli (np. cienka linia obramowania).
    """
    zbiorczo: dict[tuple[int, int, int], list[Any]] = {}
    ekrany_koloru: dict[tuple[int, int, int], set[str]] = {}

    for nazwa_pliku, kubelki in kubelki_per_ekran.items():
        for klucz, wpis in kubelki.items():
            globalny = zbiorczo.get(klucz)
            if globalny is None:
                zbiorczo[klucz] = [wpis[0], wpis[1], wpis[2], wpis[3]]
                ekrany_koloru[klucz] = {nazwa_pliku}
            else:
                globalny[0] += wpis[0]
                globalny[1] += wpis[1]
                globalny[2] += wpis[2]
                globalny[3] += wpis[3]
                ekrany_koloru[klucz].add(nazwa_pliku)

    suma_pikseli_wszystkich = sum(wpis[0] for wpis in zbiorczo.values())

    posortowane = sorted(
        zbiorczo.items(),
        key=lambda kv: (len(ekrany_koloru[kv[0]]), kv[1][0]),
        reverse=True,
    )
    wynik: list[dict[str, Any]] = []
    for klucz, wpis in posortowane:
        hex_koloru, rgb = centroid_hex(wpis)
        wynik.append(
            {
                "hex": hex_koloru,
                "rgb": list(rgb),
                "liczba_ekranow": len(ekrany_koloru[klucz]),
                "laczny_udzial_procent": round(100 * wpis[0] / suma_pikseli_wszystkich, 4),
                "suma_pikseli": wpis[0],
                "ekrany": sorted(ekrany_koloru[klucz]),
            }
        )
    return wynik


def znajdz_rozjazdy(
    palety_per_ekran: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Pary kolorów bliskich sobie (< odległość ≤), z RÓŻNYCH ekranów.

    Kandydatami są tylko kolory znaczące na swoim ekranie (≥ `MIN_UDZIAL_
    DO_PORLOWNAN`) — inaczej porównanie zalałyby jednopikselowe resztki
    antyaliasingu, których nazbierałoby się tysiące par bez żadnej treści.
    „Różne ekrany" jest odczytane jako: zbiory ekranów obu kolorów są
    ROZŁĄCZNE — jeśli oba kolory występują razem na tym samym ekranie, to
    świadomie dwa różne kolory obok siebie, nie rozjazd tego samego tokenu.
    """
    kandydaci: dict[tuple[int, int, int], dict[str, Any]] = {}
    for nazwa_pliku, paleta in palety_per_ekran.items():
        for wpis in paleta:
            if wpis["procent"] < 100 * MIN_UDZIAL_DO_PORLOWNAN:
                continue
            klucz = tuple(wpis["klucz_kubelka"])
            zapis = kandydaci.get(klucz)
            if zapis is None:
                kandydaci[klucz] = {"hex": wpis["hex"], "rgb": wpis["rgb"], "ekrany": {nazwa_pliku}}
            else:
                zapis["ekrany"].add(nazwa_pliku)

    pozycje = list(kandydaci.items())
    pary: list[dict[str, Any]] = []
    for i in range(len(pozycje)):
        klucz_a, dane_a = pozycje[i]
        for j in range(i + 1, len(pozycje)):
            klucz_b, dane_b = pozycje[j]
            if not dane_a["ekrany"].isdisjoint(dane_b["ekrany"]):
                continue
            ra, ga, ba = dane_a["rgb"]
            rb, gb, bb = dane_b["rgb"]
            odleglosc = ((ra - rb) ** 2 + (ga - gb) ** 2 + (ba - bb) ** 2) ** 0.5
            if odleglosc <= PROG_PERCEPCYJNY:
                pary.append(
                    {
                        "kolor_a": dane_a["hex"],
                        "ekrany_a": sorted(dane_a["ekrany"]),
                        "kolor_b": dane_b["hex"],
                        "ekrany_b": sorted(dane_b["ekrany"]),
                        "odleglosc_rgb": round(odleglosc, 2),
                    }
                )
    pary.sort(key=lambda p: p["odleglosc_rgb"])
    return pary


def kandydaci_na_skale(profile: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Globalne zliczenie odstępów ze wszystkich profili kolumn — kandydaci na skalę."""
    licznik: Counter[int] = Counter()
    for profil in profile.values():
        for wpis in profil["najczestsze_odstepy"]:
            licznik[wpis["odstep_px"]] += wpis["wystapien"]
    return [
        {"odstep_px": odstep, "wystapien_lacznie": ile}
        for odstep, ile in licznik.most_common(15)
    ]


def zmierz(katalog: Path, pliki: list[Path]) -> dict[str, Any]:
    """Pełny pomiar dla listy plików — zwraca strukturę gotową do JSON i raportu."""
    makiety: list[dict[str, Any]] = []
    kubelki_per_ekran: dict[str, dict[tuple[int, int, int], list[Any]]] = {}
    palety_per_ekran: dict[str, list[dict[str, Any]]] = {}
    profile_per_ekran: dict[str, dict[str, Any]] = {}

    for sciezka in pliki:
        with Image.open(sciezka) as obraz:
            szerokosc, wysokosc = obraz.size
            liczba_pikseli = szerokosc * wysokosc
            kubelki = zbuduj_kubelki(obraz)
            paleta = paleta_ekranu(kubelki, liczba_pikseli)
            profil = profil_kolumny_srodkowej(obraz)

        kubelki_per_ekran[sciezka.name] = kubelki
        palety_per_ekran[sciezka.name] = paleta
        profile_per_ekran[sciezka.name] = profil

        makiety.append(
            {
                "plik": sciezka.name,
                "szerokosc": szerokosc,
                "wysokosc": wysokosc,
                "liczba_pikseli": liczba_pikseli,
                "liczba_unikalnych_kubelkow": len(kubelki),
                "paleta_99proc": paleta,
                "profil_kolumny_srodkowej": profil,
            }
        )

    return {
        "makiety": makiety,
        "paleta_wspolna": paleta_wspolna(kubelki_per_ekran),
        "rozjezdzajace_sie_pary": znajdz_rozjazdy(palety_per_ekran),
        "kandydaci_na_skale_odstepow": kandydaci_na_skale(profile_per_ekran),
    }


def wypisz_raport(wynik: dict[str, Any], katalog: Path, czas_biegu: float) -> None:
    """Czytelny raport tekstowy na stdout — patrz zadanie."""
    print(f"=== pomiar palet makiet: {katalog} ===")
    print(f"próg zwijania: krok kwantyzacji {KROK_KUBELKA} na kanał RGB (siatka {256 // KROK_KUBELKA} poziomów)")
    print(f"próg percepcyjny (rozjazdy): odległość euklidesowa RGB ≤ {PROG_PERCEPCYJNY}")
    print(f"liczba przetworzonych makiet: {len(wynik['makiety'])}\n")

    print("--- 1. Wymiary i paleta per ekran (kolory do 99% pokrycia) ---")
    for m in wynik["makiety"]:
        print(f"\n{m['plik']}  {m['szerokosc']}×{m['wysokosc']} px  ({m['liczba_unikalnych_kubelkow']} kubełków po zwinięciu)")
        for k in m["paleta_99proc"]:
            print(f"    {k['hex']}  {k['procent']:6.2f}%  {k['piksele']:>9,} px")
        profil = m["profil_kolumny_srodkowej"]
        odstepy = ", ".join(f"{o['odstep_px']}px×{o['wystapien']}" for o in profil["najczestsze_odstepy"][:6])
        print(f"    profil kolumny środkowej: {profil['liczba_krawedzi']} krawędzi; najczęstsze odstępy: {odstepy or '(brak)'}")

    print("\n--- 2. Paleta wspólna (top 20, malejąco po liczbie ekranów) ---")
    for w in wynik["paleta_wspolna"][:20]:
        print(f"  {w['hex']}  {w['liczba_ekranow']:>2} ekranów  {w['laczny_udzial_procent']:6.2f}% łącznie  {w['suma_pikseli']:>10,} px")

    print(f"\n--- 3. Kolory rozjeżdżające się ({len(wynik['rozjezdzajace_sie_pary'])} par) ---")
    if not wynik["rozjezdzajace_sie_pary"]:
        print("  brak par w zadanym progu percepcyjnym")
    for p in wynik["rozjezdzajace_sie_pary"]:
        print(
            f"  {p['kolor_a']} (na: {', '.join(p['ekrany_a'])})  <->  "
            f"{p['kolor_b']} (na: {', '.join(p['ekrany_b'])})  odległość={p['odleglosc_rgb']}"
        )

    print("\n--- 4. Kandydaci na skalę odstępów (suma po wszystkich ekranach) ---")
    for k in wynik["kandydaci_na_skale_odstepow"]:
        print(f"  {k['odstep_px']:>4} px  ×{k['wystapien_lacznie']}")

    print(f"\nBieg trwał {czas_biegu:.2f} s.")


def uruchom(argv: list[str] | None = None) -> int:
    """Parsuje argumenty, mierzy, drukuje raport, zapisuje JSON. Zwraca kod wyjścia."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--katalog", type=Path, default=KATALOG_MAKIET, help="katalog z makietami PNG")
    parser.add_argument("--tylko", nargs="+", default=None, help="ograniczenie do wskazanych nazw plików")
    parser.add_argument("--json", type=Path, default=DOMYSLNY_JSON, help="ścieżka wyjściowa pliku JSON")
    args = parser.parse_args(argv)

    katalog: Path = args.katalog
    if not katalog.is_dir():
        print(
            f"Brak katalogu makiet: {katalog}\n"
            "Obrazy są poza gitem (`.gitignore` blokuje `*.png`) — jeżeli pracujesz "
            "na świeżym klonie repozytorium, ten skrypt nie ma na czym liczyć.",
            file=sys.stderr,
        )
        return 1

    try:
        pliki = znajdz_pliki_makiet(katalog, args.tylko)
    except FileNotFoundError as blad:
        print(str(blad), file=sys.stderr)
        return 1

    if not pliki:
        print(f"Katalog {katalog} nie zawiera żadnego pliku PNG.", file=sys.stderr)
        return 1

    poczatek = time.perf_counter()
    wynik = zmierz(katalog, pliki)
    czas_biegu = time.perf_counter() - poczatek

    wypisz_raport(wynik, katalog, czas_biegu)

    sciezka_json: Path = args.json
    wynik_json = {
        "prog_zwijania_krok": KROK_KUBELKA,
        "prog_percepcyjny": PROG_PERCEPCYJNY,
        "prog_krawedzi": PROG_KRAWEDZI,
        "pokrycie_palety": POKRYCIE_PALETY,
        "czas_biegu_sekundy": round(czas_biegu, 3),
        **wynik,
    }
    sciezka_json.parent.mkdir(parents=True, exist_ok=True)
    sciezka_json.write_text(json.dumps(wynik_json, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nJSON zapisany: {sciezka_json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(uruchom())
