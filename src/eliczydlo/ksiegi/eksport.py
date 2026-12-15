"""Eksporty deterministyczne ksiąg do `dane/eksport/`.

Konwencja przejęta bez zmian z `kpir/eksport.py` („po
każdej operacji zamknięcia program zrzuca stan do posortowanych plików
tekstowych i to one wchodzą do gita"):

* jawny porządek wierszy — tu pochodzi z odczytu, który już jest
  posortowany (`obroty_salda.zestawienie` sortuje po numerze konta,
  `ksiega_glowna.ksiega_konta` po dacie, numerze dekretu i `lp`), więc
  ten moduł niczego nie przestawia i nie ma prawa;
* `csv.writer(..., lineterminator="\\n")`, żeby wynik nie zależał od
  platformy — moduł `csv` domyślnie pisze `\\r\\n`;
* ani jednego znacznika czasu GENERACJI w treści pliku: ten sam stan
  bazy ma dać bajt w bajt ten sam plik, inaczej każdy zrzut byłby
  zmianą w gicie.

## Dlaczego kwoty z kropką, a nie z przecinkiem

`core.kwoty.formatuj_kwote` pisze przecinek, bo formatuje DLA CZŁOWIEKA
na ekranie. Tutaj piszemy do pliku, który ma być czytany przez program —
arkusz, skrypt, `git diff` — i który stoi obok `kpir-{rok}.csv`, gdzie
kwoty leżą z kropką, bo tak trzyma je baza. Dwie konwencje w jednym
katalogu byłyby pułapką na pierwszym wczytaniu.

## Wiersz RAZEM

Zestawienie obrotów i sald KOŃCZY SIĘ sumami kolumn — nie jako ozdoba,
tylko dlatego, że w tym dokumencie sumy SĄ treścią: bez nich plik jest
listą sald, a nie zestawieniem, którego cała funkcja polega na tym, że
dwie pary kolumn się domykają. Wiersz jest oznaczony w kolumnie konta
napisem `RAZEM`, którego żaden numer konta nie może przyjąć (numer
zaczyna się cyfrą).
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path

from eliczydlo.ksiegi.ksiega_glowna import KsiegaKonta
from eliczydlo.ksiegi.obroty_salda import ZestawienieObrotowISald
from eliczydlo.ksiegi.sprawozdanie import Sprawozdanie

_GROSZ = Decimal("0.01")

#: Oznaczenie wiersza sum. Numer konta zaczyna się cyfrą zespołu (0–8),
#: więc ta wartość nie może się z żadnym numerem zderzyć.
WIERSZ_SUM = "RAZEM"

_POLA_ZESTAWIENIA: tuple[str, ...] = (
    "konto",
    "nazwa",
    "bo_wn",
    "bo_ma",
    "obroty_wn",
    "obroty_ma",
    "saldo_wn",
    "saldo_ma",
)

_POLA_KSIEGI: tuple[str, ...] = (
    "data_operacji",
    "data_zaksiegowania",
    "dekret",
    "konto",
    "strona",
    "kwota",
    "saldo_narastajaco",
    "storno",
    "opis_dekretu",
    "opis_zapisu",
)


def _kwota(wartosc: Decimal) -> str:
    """Kwota jako napis z kropką i zawsze dwoma miejscami po przecinku.

    `quantize` nie zaokrągla tu niczego naprawdę — kwoty w księgach
    powstają z groszy i mają najwyżej dwa miejsca — ale wymusza stałą
    postać zapisu: bez niego `Decimal(123000) / 100` wypisałoby się jako
    `1230`, a `Decimal(123050) / 100` jako `1230.5`, i plik miałby dwie
    konwencje naraz."""
    return str(wartosc.quantize(_GROSZ))


def eksportuj_zestawienie(
    zestawienie: ZestawienieObrotowISald, sciezka: Path
) -> Path:
    """`obroty-salda-{od}_{na_dzien}.csv` — jeden wiersz na konto plus
    wiersz sum.

    Zestawienie NIE jest tu sprawdzane: `sprawdz` należy do wołającego,
    bo to on wie, czy niezgodność ma zatrzymać eksport, czy zostać
    zapisana jako dowód awarii. Zapis pliku, który cicho odmawia przy
    niezgodności, odbiera tę drugą możliwość."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(_POLA_ZESTAWIENIA)
        for w in zestawienie.wiersze:
            writer.writerow(
                [
                    w.konto_numer,
                    w.konto_nazwa,
                    _kwota(w.bo_wn),
                    _kwota(w.bo_ma),
                    _kwota(w.obroty_wn),
                    _kwota(w.obroty_ma),
                    _kwota(w.saldo_wn),
                    _kwota(w.saldo_ma),
                ]
            )
        writer.writerow(
            [
                WIERSZ_SUM,
                "",
                _kwota(zestawienie.suma_bo_wn),
                _kwota(zestawienie.suma_bo_ma),
                _kwota(zestawienie.suma_obrotow_wn),
                _kwota(zestawienie.suma_obrotow_ma),
                _kwota(zestawienie.suma_sald_wn),
                _kwota(zestawienie.suma_sald_ma),
            ]
        )
    return sciezka


def eksportuj_ksiege_konta(ksiega: KsiegaKonta, sciezka: Path) -> Path:
    """`ksiega-glowna-{konto}-{od}_{do}.csv` — zapisy konta z saldem
    narastającym.

    Pierwszy wiersz danych to BILANS OTWARCIA konta, bez kwoty i bez
    strony: saldo narastające zaczyna się od liczby, która nie pochodzi
    z żadnego zapisu tego okresu, i plik, który ją przemilcza, każe
    czytającemu zgadywać, skąd wzięła się różnica między sumą kolumny
    kwot a ostatnim saldem."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(_POLA_KSIEGI)
        writer.writerow(
            [
                ksiega.od.isoformat(),
                "",
                "",
                ksiega.konto.numer,
                "",
                "",
                _kwota(ksiega.saldo_poczatkowe),
                "",
                "bilans otwarcia",
                "",
            ]
        )
        for w in ksiega.wiersze:
            writer.writerow(
                [
                    w.data_operacji.isoformat(),
                    w.data_zaksiegowania.isoformat(),
                    w.numer_dekretu,
                    w.konto_numer,
                    w.strona,
                    _kwota(w.kwota),
                    _kwota(w.saldo_narastajaco),
                    "storno" if w.storno else "",
                    w.opis_dekretu,
                    "" if w.opis_zapisu is None else w.opis_zapisu,
                ]
            )
    return sciezka


_POLA_SPRAWOZDANIA: tuple[str, ...] = ("czesc", "pozycja", "tytul", "kwota", "kwota_poprzedni")


def _kwota_poprzednia(kwota: Decimal | None) -> str:
    """Pusta komórka znaczy brak roku porównawczego, a nie zero."""
    return "" if kwota is None else _kwota(kwota)


def sprawozdanie_csv(sprawozdanie: Sprawozdanie) -> bytes:
    """Bilans i RZiS w JEDNYM pliku, rozdzielone kolumną `czesc`.

    Jeden plik, a nie trzy, bo te trzy części są jednym dokumentem i
    czyta się je razem: pozycja „Zysk (strata) netto" w pasywach JEST
    ostatnią liczbą rachunku zysków i strat, a rozbicie na osobne pliki
    pozwoliłoby wysłać jedną połowę bez drugiej.

    Wiersze `RAZEM` są dopisane dla aktywów i pasywów z tego samego
    powodu, co w zestawieniu obrotów i sald: w tym dokumencie sumy SĄ
    treścią — bez nich plik jest listą pozycji, a nie bilansem, którego
    cała funkcja polega na tym, że obie strony wychodzą równo.

    Sprawozdanie NIE jest tu sprawdzane: `sprawdz` należy do
    wołającego, dokładnie jak przy zestawieniu obrotów i sald."""
    with io.StringIO(newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(_POLA_SPRAWOZDANIA)
        for w in sprawozdanie.aktywa:
            writer.writerow(["aktywa", w.pozycja, w.tytul, _kwota(w.kwota), _kwota_poprzednia(w.kwota_poprzedni)])
        kontrole = sprawozdanie.kontrole_poprzedniego
        writer.writerow(
            ["aktywa", WIERSZ_SUM, "", _kwota(sprawozdanie.suma_aktywow),
             "" if kontrole is None else _kwota(kontrole.suma_aktywow)]
        )
        for w in sprawozdanie.pasywa:
            writer.writerow(["pasywa", w.pozycja, w.tytul, _kwota(w.kwota), _kwota_poprzednia(w.kwota_poprzedni)])
        writer.writerow(
            ["pasywa", WIERSZ_SUM, "", _kwota(sprawozdanie.suma_pasywow),
             "" if kontrole is None else _kwota(kontrole.suma_pasywow)]
        )
        for w in sprawozdanie.rzis:
            writer.writerow(["rzis", w.pozycja, w.tytul, _kwota(w.kwota), _kwota_poprzednia(w.kwota_poprzedni)])
        writer.writerow(
            [
                "rzis",
                "WYNIK",
                "Zysk (strata) netto",
                _kwota(sprawozdanie.wynik_netto),
                "" if kontrole is None else _kwota(kontrole.wynik_netto),
            ]
        )
        return f.getvalue().encode("utf-8")


def nazwa_pliku_sprawozdania(sprawozdanie: Sprawozdanie) -> str:
    """`sprawozdanie-zal{n}-{od}_{na_dzien}.csv`.

    Numer załącznika wchodzi do NAZWY, nie tylko do treści: to samo
    okresowo te same daty, policzone wedle innego załącznika, są innym
    dokumentem — a plik, który je nadpisuje, kasuje dowód, w którym
    wariancie sprawozdanie faktycznie złożono."""
    return (
        f"sprawozdanie-zal{sprawozdanie.zalacznik}-"
        f"{sprawozdanie.okres.data_od.isoformat()}_"
        f"{sprawozdanie.na_dzien.isoformat()}.csv"
    )


def nazwa_pliku_zestawienia(zestawienie: ZestawienieObrotowISald) -> str:
    """Nazwa bez znaków spoza `[0-9a-z-_.]`.

    Nazwa okresu obrotowego jest etykietą dla człowieka („14.07.2026–
    31.12.2027”) i wolno w niej postawić myślnik długi albo spację —
    więc nazwa pliku bierze się z DAT, nie z niej. Daty są zarazem tym,
    co jednoznacznie identyfikuje zrzut: ten sam okres, przycięty na
    inny dzień, to inny plik, a nie nadpisanie poprzedniego."""
    trzon = f"obroty-salda-{zestawienie.od.isoformat()}_{zestawienie.na_dzien.isoformat()}"
    return f"{trzon}-syntetycznie.csv" if zestawienie.syntetycznie else f"{trzon}.csv"


def nazwa_pliku_ksiegi(ksiega: KsiegaKonta) -> str:
    return (
        f"ksiega-glowna-{ksiega.konto.numer}-"
        f"{ksiega.od.isoformat()}_{ksiega.do.isoformat()}.csv"
    )
