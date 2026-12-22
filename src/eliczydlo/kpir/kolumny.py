"""19 kolumn KPIR wg wzoru Dz.U. 2025 poz. 1299 (obowiązuje od 01.01.2026).

Mapowanie zweryfikowane wprost z załącznikiem do rozporządzenia
(https://dziennikustaw.gov.pl/D2025000129901.pdf) — 
deklaracje-kpir.md i plan zadanie: "Do zrobienia zostaje
wyłącznie zakodowanie tabeli [...] NIE powtarza weryfikacji."
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple


class Kolumna(NamedTuple):
    nr: int
    nazwa: str
    skrot: str


#: Nazwy kolumn 1-19, indeksowane numerem kolumny wg wzoru 2026.
#:
#: `skrot` to skrócone brzmienie do nagłówka tabeli GUI (przy 19
#: kolumnach pełne nazwy z rozporządzenia się nie mieszczą i obcinają
#: w środku wyrazu). GUI dokleja numer kolumny
#: (`nr`) przed skrótem i pokazuje pełną `nazwa` w podpowiedzi — skrót
#: żyje tutaj, nie w GUI, żeby nie rozjechał się z księgą przy zmianie
#: wzoru KPIR.
KOLUMNY: tuple[Kolumna, ...] = (
    Kolumna(1, "Lp.", "Lp."),
    Kolumna(2, "Data zdarzenia gospodarczego", "Data zdarzenia"),
    Kolumna(
        3,
        "Numer identyfikujący fakturę wystawioną przy użyciu KSeF",
        "Nr KSeF",
    ),
    Kolumna(4, "Inny numer dowodu księgowego", "Nr dowodu"),
    Kolumna(
        5,
        "Identyfikator podatkowy kontrahenta (z kodem kraju)",
        "Id. podatkowy",
    ),
    Kolumna(6, "Kontrahent — imię i nazwisko / nazwa", "Kontrahent"),
    Kolumna(7, "Kontrahent — adres", "Adres kontrah."),
    Kolumna(8, "Opis zdarzenia gospodarczego", "Opis zdarzenia"),
    Kolumna(9, "Wartość sprzedanych towarów i usług", "Wart. sprzedanych"),
    Kolumna(10, "Pozostałe przychody", "Pozostałe przych."),
    Kolumna(11, "Razem przychód", "Razem przychód"),
    Kolumna(
        12,
        "Zakup towarów handlowych i materiałów wg cen zakupu",
        "Zakup towarów",
    ),
    Kolumna(13, "Koszty uboczne zakupu", "Koszty uboczne"),
    Kolumna(14, "Wynagrodzenia w gotówce i w naturze", "Wynagrodzenia"),
    Kolumna(15, "Pozostałe wydatki", "Pozostałe wydatki"),
    Kolumna(16, "Razem wydatki", "Razem wydatki"),
    Kolumna(17, "wolna", "wolna"),
    Kolumna(18, "Koszty działalności badawczo-rozwojowej", "Koszty B+R"),
    Kolumna(19, "Uwagi", "Uwagi"),
)

#: Numery kolumn kosztu (wydatków), na które księguje się faktura zakupu:
#: `kpir.model.zaksieguj_fakture_zakupu` przyjmuje dokładnie jedną z nich
#: w `kolumna_kosztu`, a reguły księgowania zakupu (`kpir.reguly`) i
#: migrująca je tabela `regula_zakupu` operują tymi samymi czterema
#: wartościami. Napisy, nie liczby: kolumna podróżuje jako wartość wyboru
#: w formularzach i jako pole bazy.
KOLUMNY_KOSZTU: tuple[str, ...] = ("12", "13", "14", "15")

# Reguła kolumn 5-7: jeśli wypełniona kolumna 5
#: (identyfikator podatkowy), kolumny 6 i 7 pozostają puste — i odwrotnie.
#: Nie dotyczy przychodu z raportów fiskalnych i dowodów wewnętrznych
#: (tam 5-7 puste niezależnie).


def waliduj_regule_5_do_7(
    kol5: str | None, kol6: str | None, kol7: str | None
) -> None:
    if kol5 and (kol6 or kol7):
        raise ValueError(
            "Kolumna 5 (identyfikator podatkowy) wypełniona — kolumny 6 i 7 "
            "muszą pozostać puste (docs)."
        )


def waliduj_razem_przychod(kol9: Decimal, kol10: Decimal, kol11: Decimal) -> None:
    """Kolumna 11 'Razem przychód' = kolumna 9 + kolumna 10."""
    if kol11 != kol9 + kol10:
        raise ValueError(
            f"kol.11 (Razem przychód)={kol11} != kol.9+kol.10={kol9 + kol10}"
        )


def waliduj_razem_wydatki(kol14: Decimal, kol15: Decimal, kol16: Decimal) -> None:
    """PUŁAPKA (objaśnienia do Dz.U. 2025 poz. 1299, pkt 14): kolumna 16
    'Razem wydatki' sumuje WYŁĄCZNIE kolumny 14 i 15. Kolumny 12 (zakup
    towarów) i 13 (koszty uboczne zakupu) do niej NIE wchodzą."""
    if kol16 != kol14 + kol15:
        raise ValueError(
            f"kol.16 (Razem wydatki)={kol16} != kol.14+kol.15={kol14 + kol15}"
        )


def koszty_do_dochodu(kol12: Decimal, kol13: Decimal, kol16: Decimal, natura: Decimal) -> Decimal:
    """Koszty ogółem do wyliczenia dochodu = kol. 12 + kol. 13 + kol. 16 minus
    wynagrodzenia w naturze ujęte w innej kolumnie (objaśnienie 22 pkt 2 lit. b).
    NIE 'suma 12-16' (kol.16 już zawiera 14+15, doliczenie osobno 14/15
    policzyłoby je podwójnie; ta funkcja bierze tylko 12, 13 i 16).
    `natura` to część kolumny 14 tego wpisu, której koszt jest też w 12, 13 albo 15.
    Bez wartości domyślnej: wołający, który pominie naturę, policzy jej koszt dwa razy.
    Wpis bez natury podaje `Decimal("0")` jawnie."""
    return kol12 + kol13 + kol16 - natura
