"""Słownik kodów tytułu ubezpieczenia ZUS — rozwinięcie słowne kodu
kanonicznego z `okres_ubezpieczenia.kod_tytulu` (migracja 0026,
sześć cyfr bez spacji, np. `'057000'`).

## Świadomie MAŁY słownik

Pełny wykaz kodów tytułu ubezpieczenia liczy kilkadziesiąt pozycji i
obejmuje m.in. etaty, umowy zlecenia, KRUS — żadnego z nich ten program
nie obsługuje i nie ma jak wiarygodnie sprawdzić ich opisu z tego
miejsca. Zakodowane są kody grupy `05` (osoby prowadzące pozarolniczą
działalność), których używa dispatch trybu składek
(`podatki.skladki_spoleczne`), oraz trzy kody umów płacowych
(`011000`, `041100`, `225000`), których używa kartoteka płacowa
(`place/kartoteka.py`).

Kody grup `01`, `04` i `22` (`011000`, `041100`, `225000`) potwierdzone
w załączniku nr 24 pkt I rozporządzenia Ministra Rodziny i Polityki
Społecznej z 9.04.2026 r. w sprawie wzorów zgłoszeń (Dz.U. 2026 poz. 518).

KOD 05 11 TO NIE KOD WŁAŚCICIELA DZIAŁALNOŚCI — to osoba WSPÓŁPRACUJĄCA
z osobą prowadzącą działalność. Dawniejsza wersja tego słownika
opisywała `051100` jako „osoba prowadząca pozarolniczą działalność
gospodarczą”, a `051000` jako „zbieg tytułów, zgłoszenie ZZA” — oba opisy
były błędne i poprawiono je wg wykazu: 05 10 to prowadzący działalność
z podstawą nie niższą niż 60% przeciętnego wynagrodzenia (pełny ZUS;
przy zbiegu z etatem przedsiębiorca zgłasza ten sam kod 05 10, opłacając
z działalności wyłącznie zdrowotną — rozstrzyga to stan faktyczny, nie
sam kod), a 05 12 to ta sama osoba prowadząca z ustalonym prawem do renty.

**Kod bez wpisu tutaj NIE jest błędem kodu** — `opis` zwraca `None`, a
warstwa usług pokazuje kod surowy zamiast zgadniętego rozwinięcia. Nigdy
odwrotnie: nie ma tu żadnego wpisu wymyślonego na zapas.

Źródło: wykaz kodów tytułu ubezpieczenia publikowany przez ZUS
(Instrukcja składania i wypełniania dokumentów ubezpieczeniowych,
zus.pl). Pozycje grupy 05 zgodne z opisami na stronach zus.pl
(„Mały ZUS plus — zgłoszenie do ubezpieczeń”: kody 05 90/05 92 i
wyrejestrowanie z 05 10/05 12; „Składki preferencyjne”: podstawa 30%
minimalnego). Kopie stron i wykaz kodów tytułu (pit.pl) trzymane są poza repozytorium. Dawniejsze `zrodlo` tego
słownika („Dz.U. 2022 poz. 2264, rozporządzenie z 21.01.2013 r.”) było
błędne — Dz.U. 2022 poz. 2264 to rozporządzenie Ministra Zdrowia o
dokumentacji medycznej, sprawdzone w ELI, i kodów tytułu nie ogłasza.
"""

from __future__ import annotations

#: klucz: kod KANONICZNY (sześć cyfr, bez spacji) -> opis słowny.
#: Kody grupy 05 wg załącznika nr 24 pkt I.1 do rozporządzenia (Dz.U. 2026 poz. 518).
_OPISY: dict[str, str] = {
    "051000": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą bez "
        "ustalonego prawa do renty, dla której podstawa wymiaru składek "
        "społecznych stanowi zadeklarowana kwota nie niższa niż 60% "
        "przeciętnego miesięcznego wynagrodzenia (składki standardowe)"
    ),
    "051100": (
        "Osoba współpracująca z osobą prowadzącą pozarolniczą działalność "
        "oraz osobą fizyczną, o której mowa w art. 18 ust. 1 ustawy z 6.03.2018 r. "
        "Prawo przedsiębiorców (nie tytuł właściciela działalności)"
    ),
    "051200": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą z ustalonym "
        "prawem do renty z tytułu niezdolności do pracy, dla której "
        "podstawa wymiaru składek społecznych stanowi zadeklarowana kwota "
        "nie niższa niż 60% przeciętnego miesięcznego wynagrodzenia "
        "(składki standardowe)"
    ),
    "054000": (
        "Osoba niepodlegająca ubezpieczeniom społecznym i podlegająca "
        "ubezpieczeniu zdrowotnemu zgodnie z art. 18 ust. 1 ustawy z "
        "6.03.2018 r. — Prawo przedsiębiorców (ulga na start)"
    ),
    "057000": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą bez "
        "ustalonego prawa do renty, dla której podstawa wymiaru składek "
        "społecznych stanowi zadeklarowana kwota nie niższa niż 30% "
        "minimalnego wynagrodzenia (składki preferencyjne)"
    ),
    "057200": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą z ustalonym "
        "prawem do renty z tytułu niezdolności do pracy, dla której "
        "podstawa wymiaru składek społecznych stanowi zadeklarowana kwota "
        "nie niższa niż 30% minimalnego wynagrodzenia (składki "
        "preferencyjne)"
    ),
    "059000": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą bez "
        "ustalonego prawa do renty, dla której podstawa wymiaru składek "
        "społecznych uzależniona jest od dochodu (Mały ZUS plus, "
        "art. 18c u.s.u.s.)"
    ),
    "059200": (
        "Osoba prowadząca pozarolniczą działalność gospodarczą z ustalonym "
        "prawem do renty z tytułu niezdolności do pracy, dla której "
        "podstawa wymiaru składek społecznych uzależniona jest od dochodu "
        "(Mały ZUS plus, art. 18c u.s.u.s.)"
    ),
    "054300": (
        "Wspólnik jednoosobowej spółki z ograniczoną odpowiedzialnością "
        "(art. 8 ust. 6 pkt 4 i art. 13 pkt 4a ustawy o systemie ubezpieczeń "
        "społecznych); składka zdrowotna z art. 81 ust. 2za"
    ),
    "011000": "Pracownik podlegający ubezpieczeniom społecznym i zdrowotnemu",
    "041100": (
        "Osoba wykonująca umowę agencyjną, zlecenia lub o świadczenie usług"
    ),
    "225000": "Osoba powołana na mocy aktu powołania oraz prokurent",
}


def opis(kod: str) -> str | None:
    """Rozwinięcie słowne kodu tytułu ubezpieczenia w postaci KANONICZNEJ
    (sześć cyfr, bez spacji) — `None`, gdy kodu nie ma w tym (celowo
    małym) słowniku. Wołający nigdy nie dostaje zgadniętego opisu."""
    return _OPISY.get(kod)


def sformatuj_do_czytania(kod_kanoniczny: str) -> str:
    """`'051100'` -> `'05 11 00'` — wyłącznie formatowanie do czytania
    (tak jak na makiecie), NIE inny kod. Baza trzyma postać kanoniczną
    (`okres_ubezpieczenia.kod_tytulu CHECK GLOB '[0-9]'x6`); ta funkcja
    nie zmienia znaczenia, tylko wstawia spacje po parze cyfr."""
    if len(kod_kanoniczny) != 6 or not kod_kanoniczny.isdigit():
        raise ValueError(
            f"Kod tytułu „{kod_kanoniczny}” nie jest postacią kanoniczną — "
            "oczekiwane dokładnie sześć cyfr bez spacji."
        )
    return f"{kod_kanoniczny[0:2]} {kod_kanoniczny[2:4]} {kod_kanoniczny[4:6]}"


def do_czytania_albo_brak(kod_kanoniczny: str) -> str:
    """Kod tytułu do pokazania. Pusty napis to miesiąc bez tytułu do składek z działalności (zawieszenie w całości,
    art. 36a ust. 2 u.s.u.s.), więc pokazuje „—”. Bez tego ekran zaliczki za taki miesiąc nie powstaje, a zaliczka
    kwartalna płatna w zawieszonym miesiącu ginie z zaległości."""
    return sformatuj_do_czytania(kod_kanoniczny) if kod_kanoniczny else "—"


def znormalizuj(kod: str) -> str:
    """Dowolny zapis (`'05 11 00'`, `'05-11-00'`, `'051100'`) -> postać
    KANONICZNA, jakiej wymaga `okres_ubezpieczenia.kod_tytulu` (CHECK w
    migracji 0026 nie przepuści spacji). Warstwa usług normalizuje TU,
    na wejściu — baza nie zgadnie, co człowiek miał na myśli.

    Podnosi `ValueError` z czytelnym komunikatem, gdy po zdjęciu spacji i
    myślników nie zostanie dokładnie sześć cyfr."""
    oczyszczony = kod.replace(" ", "").replace("-", "")
    if len(oczyszczony) != 6 or not oczyszczony.isdigit():
        raise ValueError(
            f"Kod tytułu ubezpieczenia „{kod}” nie da się sprowadzić do sześciu "
            "cyfr — sprawdź zapis (oczekiwane np. '05 11 00' albo '051100')."
        )
    return oczyszczony
