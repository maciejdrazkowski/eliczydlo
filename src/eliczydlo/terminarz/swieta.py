"""Wielkanoc i polskie święta ustawowe wolne od pracy — policzone
algorytmicznie, nie wpisane jako lista dat (:
"program ma działać w 2027 i dalej", a lista dat wpisana na sztywno
przestałaby być prawdą po pierwszym nieobjętym roku).

Wielkanoc: algorytm Meeusa/Butchera dla kalendarza gregoriańskiego
(poprawny dla lat 1583+, a więc dla każdego roku, w którym ten program
może działać). Zweryfikowany wprost wynikiem dla lat 2024-2030 —
2024-03-31, 2025-04-20, 2026-04-05, 2027-03-28, 2028-04-16, 2029-04-01,
2030-04-21 — zgodnie z powszechnie publikowanym kalendarzem liturgicznym.
"""

from __future__ import annotations

from datetime import date, timedelta


def wielkanoc(rok: int) -> date:
    """Data Niedzieli Wielkanocnej dla danego roku (kalendarz
    gregoriański) — algorytm Meeusa/Butchera."""
    a = rok % 19
    b = rok // 100
    c = rok % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    miesiac = (h + l - 7 * m + 114) // 31
    dzien = ((h + l - 7 * m + 114) % 31) + 1
    return date(rok, miesiac, dzien)


def swieta_ustawowe(rok: int) -> frozenset[date]:
    """Dni ustawowo wolne od pracy w Polsce (ustawa z 18.01.1951 r. o
    dniach wolnych od pracy, art. 1) dla danego roku.

    Stałe daty: 1.01 (Nowy Rok), 6.01 (Trzech Króli), 1.05 (Święto
    Pracy), 3.05 (Święto Konstytucji 3 Maja), 15.08 (Wniebowzięcie NMP),
    1.11 (Wszystkich Świętych), 11.11 (Niepodległości), 25-26.12
    (Boże Narodzenie). 24.12 (Wigilia) jest dniem wolnym od ustawy
    z 6.12.2024 r. (Dz.U. 2024 poz. 1965, weszła w życie 1.02.2025),
    więc za lata wcześniejsze 24 grudnia pozostaje dniem roboczym.

    Ruchome, liczone od Wielkanocy: Poniedziałek Wielkanocny (+1 dzień),
    Zielone Świątki / Zesłanie Ducha Świętego (+49 dni), Boże Ciało
    (+60 dni)."""
    wielkanocna_niedziela = wielkanoc(rok)

    swieta: list[date] = [
        date(rok, 1, 1),
        date(rok, 1, 6),
        wielkanocna_niedziela,
        wielkanocna_niedziela + timedelta(days=1),
        date(rok, 5, 1),
        date(rok, 5, 3),
        wielkanocna_niedziela + timedelta(days=49),
        wielkanocna_niedziela + timedelta(days=60),
        date(rok, 8, 15),
        date(rok, 11, 1),
        date(rok, 11, 11),
        date(rok, 12, 25),
        date(rok, 12, 26),
    ]
    # Wigilia: dzień wolny od ustawy z 6.12.2024 r. (Dz.U. 2024 poz. 1965,
    # weszła w życie 1.02.2025), czyli pierwszy raz 24.12.2025; rok 2024
    # i wcześniejsze mają 24 grudnia jeszcze dniem roboczym.
    if rok >= 2025:
        swieta.append(date(rok, 12, 24))
    return frozenset(swieta)


def ostatni_dzien_roboczy_przed(dzien: date) -> date:
    """Ostatni dzień roboczy poprzedzający `dzien` (sam `dzien` się nie liczy):
    pomija soboty, niedziele i dni ustawowo wolne od pracy, także te z
    poprzedniego roku. Tak liczy art. 31a ust. 1 i 2 ustawy o VAT (kurs NBP
    z ostatniego dnia roboczego poprzedzającego dzień powstania obowiązku
    podatkowego albo wystawienia faktury) oraz art. 11a ust. 1 ustawy o PIT
    (dzień roboczy przed dniem uzyskania przychodu)."""
    kandydat = dzien - timedelta(days=1)
    while kandydat.weekday() >= 5 or kandydat in swieta_ustawowe(kandydat.year):
        kandydat -= timedelta(days=1)
    return kandydat


def _czy_dzien_roboczy(dzien: date) -> bool:
    """Nie sobota, nie niedziela, nie święto ustawowe — ten sam predykat,
    na którym stoi `terminarz.model.przesun_na_dzien_roboczy`. Dzień
    roboczy to dzień niebędący sobotą, niedzielą ani dniem ustawowo
    wolnym; święta liczy `terminarz.swieta.swieta_ustawowe`. W biegu
    terminu liczonego w dniach roboczych dzień zdarzenia nie wchodzi
    do biegu (art. 12 § 1 Ordynacji podatkowej, t.j. Dz.U. 2026
    poz. 622), a § 5 przesuwa tylko ostatni dzień terminu przypadający
    na dzień wolny."""
    if dzien.weekday() >= 5:
        return False
    return dzien not in swieta_ustawowe(dzien.year)


def dzien_roboczy_numer(od: date, numer: int) -> date:
    """`numer`-ty dzień roboczy PO dacie `od` — dnia zdarzenia nie liczy
    się (art. 12 § 1 Ordynacji podatkowej, t.j. Dz.U. 2026 poz. 622).
    Pętla po dniach z pomijaniem sobót, niedziel i świąt (predykat
    `_czy_dzien_roboczy`), a NIE „+n dni kalendarzowych i przesunięcie":
    przeszkody w biegu terminu go wydłużają, więc siódmy dzień roboczy
    od środy 28.04.2027 to 10.05.2027 (1.05 sobota, 3.05 święto,
    8-9.05 weekend), a nie 5.05.2027."""
    dzien = od
    policzone = 0
    while policzone < numer:
        dzien += timedelta(days=1)
        if _czy_dzien_roboczy(dzien):
            policzone += 1
    return dzien
