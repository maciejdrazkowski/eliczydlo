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

import io
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.ksiegi.ksiega_glowna import KsiegaKonta
from eliczydlo.ksiegi.model import STATUSY_W_KSIEGACH, OkresObrotowy, Strona, nr_w_dzienniku_join, z_groszy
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
    "obroty_wn_okres",
    "obroty_ma_okres",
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
    "numer_dowodu",
    "data_dowodu",
    "wykaz_dowodow",
)


def _kwota(wartosc: Decimal) -> str:
    """Kwota jako napis z kropką i zawsze dwoma miejscami po przecinku.

    `quantize` nie zaokrągla tu niczego naprawdę — kwoty w księgach
    powstają z groszy i mają najwyżej dwa miejsca — ale wymusza stałą
    postać zapisu: bez niego `Decimal(123000) / 100` wypisałoby się jako
    `1230`, a `Decimal(123050) / 100` jako `1230.5`, i plik miałby dwie
    konwencje naraz."""
    return str(wartosc.quantize(_GROSZ))


@dataclass(frozen=True)
class NaglowekKsiegi:
    """Oznaczenie pliku CSV ksiąg: jednostka, księga, okres, program.

    Bez niego plik to same liczby, które da się przypisać do dowolnej
    jednostki i dowolnego roku. Wiersze nagłówka idą przed tabelą i są
    w pliku jeden raz, bo cały plik ma być czytelny jako jeden dokument."""

    nazwa_jednostki: str
    nazwa_ksiegi: str
    okres_od: date
    okres_do: date
    nazwa_programu: str


def wiersze_naglowka(naglowek: NaglowekKsiegi) -> list[list[str]]:
    return [
        ["jednostka", naglowek.nazwa_jednostki],
        ["ksiega", naglowek.nazwa_ksiegi],
        ["okres", naglowek.okres_od.isoformat(), naglowek.okres_do.isoformat()],
        ["program", naglowek.nazwa_programu],
    ]


def eksportuj_zestawienie(
    zestawienie: ZestawienieObrotowISald, sciezka: Path, naglowek: NaglowekKsiegi
) -> Path:
    """`obroty-salda-{od}_{na_dzien}.csv`: nagłówek pliku, jeden wiersz na
    konto plus wiersz sum.

    Zestawienie NIE jest tu sprawdzane: `sprawdz` należy do wołającego,
    bo to on wie, czy niezgodność ma zatrzymać eksport, czy zostać
    zapisana jako dowód awarii. Zapis pliku, który cicho odmawia przy
    niezgodności, odbiera tę drugą możliwość."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerows(wiersze_naglowka(naglowek))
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
                    _kwota(w.obroty_wn_okres),
                    _kwota(w.obroty_ma_okres),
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
                _kwota(zestawienie.suma_obrotow_okres_wn),
                _kwota(zestawienie.suma_obrotow_okres_ma),
            ]
        )
    return sciezka


def eksportuj_ksiege_konta(ksiega: KsiegaKonta, sciezka: Path, naglowek: NaglowekKsiegi) -> Path:
    """`ksiega-glowna-{konto}-{od}_{do}.csv` (z analityką: `ksiega-glowna-{konto}-z-analityka-{od}_{do}.csv`):
    nagłówek pliku, zapisy konta z saldem narastającym.

    Pierwszy wiersz danych to BILANS OTWARCIA konta, bez kwoty i bez
    strony: saldo narastające zaczyna się od liczby, która nie pochodzi
    z żadnego zapisu tego okresu, i plik, który ją przemilcza, każe
    czytającemu zgadywać, skąd wzięła się różnica między sumą kolumny
    kwot a ostatnim saldem."""
    if ksiega.z_analityka:
        # Nagłówek mówi, który wariant ma przed sobą czytający, bez zgadywania z nazwy pliku.
        naglowek = replace(naglowek, nazwa_ksiegi=f"{naglowek.nazwa_ksiegi}, z analityką")
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerows(wiersze_naglowka(naglowek))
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
                "",
                "",
                "",
            ]
        )
        for w in ksiega.wiersze:
            # Wykaz zbiorczy bywa wieloliniowy; wiersz pliku ma zostać jednym wierszem, jak na wydruku.
            wykaz = "" if w.wykaz_dowodow is None else " ".join(w.wykaz_dowodow.split())
            writer.writerow(
                [
                    w.data_operacji.isoformat(),
                    w.data_zaksiegowania.isoformat(),
                    "" if w.numer_dekretu is None else w.numer_dekretu,
                    w.konto_numer,
                    w.strona,
                    _kwota(w.kwota),
                    _kwota(w.saldo_narastajaco),
                    "storno" if w.storno else "",
                    w.opis_dekretu,
                    "" if w.opis_zapisu is None else w.opis_zapisu,
                    "" if w.numer_dowodu is None else w.numer_dowodu,
                    "" if w.data_dowodu is None else w.data_dowodu,
                    wykaz,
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
        writer = pisarz_csv(f, lineterminator="\n")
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
    """Wariant z analityką ma przyrostek `-z-analityka`: bez niego ten sam konto i okres
    dałyby plik, który nadpisuje ten z CLI `--z-analityka` albo odwrotnie."""
    przyrostek = "-z-analityka" if ksiega.z_analityka else ""
    return (
        f"ksiega-glowna-{ksiega.konto.numer}{przyrostek}-"
        f"{ksiega.od.isoformat()}_{ksiega.do.isoformat()}.csv"
    )


# ---------------------------------------------------------------------
# Wydruk dziennika
#
# Dziennik to chronologiczne ujęcie zapisów okresu (UoR art. 14 ust. 1), a
# wydruk komputerowy ma automatycznie numerowane strony z oznaczeniem
# pierwszej i ostatniej oraz sumy liczone ciągle przez cały rok (art. 13
# ust. 5 i art. 14 ust. 2). Suma na ostatniej stronie musi być tą samą liczbą,
# którą daje zestawienie obrotów i sald, bo to ona łączy dziennik z księgą
# główną.

#: Zapisów na stronie wydruku. Stała, a nie parametr: numer strony, pod
#: którym czytający szuka zapisu, nie może zależeć od tego, kto drukował.
WIERSZY_NA_STRONIE = 40


@dataclass(frozen=True)
class WierszDziennika:
    """Jeden zapis (jedna strona konta) z dziennika okresu.

    `obroty_*_narastajaco` to suma obrotów od początku okresu do tego
    zapisu włącznie. Bilans otwarcia nie wchodzi do obrotów, tak jak nie
    wchodzi do obrotów zestawienia, więc jego wiersz niesie poprzednią sumą.

    `numer_dowodu` i `data_dowodu` to numer i data dowodu: z kartoteki, gdy dekret
    ma dokument, a w przeciwnym razie wpisane przy księgowaniu. Pusty numer znaczy,
    że dowodu nie podano, a nie że go nie ma. `wykaz_dowodow` niesie wykaz dekretu zbiorczego."""

    #: Ciągły numer w dzienniku okresu; `None` dla bilansu otwarcia (nie wchodzi do dziennika).
    numer_dekretu: int | None
    data_operacji: date
    data_zaksiegowania: date
    konto_numer: str
    strona: Strona
    kwota: Decimal
    opis: str
    osoba_odpowiedzialna: str | None
    typ_dowodu: str | None
    bilans_otwarcia: bool
    obroty_wn_narastajaco: Decimal
    obroty_ma_narastajaco: Decimal
    numer_dowodu: str | None = None
    data_dowodu: str | None = None
    wykaz_dowodow: str | None = None


@dataclass(frozen=True)
class StronaDziennika:
    numer: int
    wiersze: tuple[WierszDziennika, ...]
    przeniesiona_wn: Decimal
    przeniesiona_ma: Decimal

    @property
    def pierwsza(self) -> bool:
        return self.numer == 1


@dataclass(frozen=True)
class WydrukDziennika:
    okres: OkresObrotowy
    nazwa_jednostki: str
    nazwa_programu: str
    data_sporzadzenia: date
    strony: tuple[StronaDziennika, ...]

    @property
    def ostatnia_strona(self) -> StronaDziennika:
        return self.strony[-1]

    @property
    def suma_wn(self) -> Decimal:
        """Suma ciągła obrotów Wn na ostatniej stronie: cały rok."""
        return _suma_strony(self.ostatnia_strona, "wn")

    @property
    def suma_ma(self) -> Decimal:
        return _suma_strony(self.ostatnia_strona, "ma")


def _suma_strony(strona: StronaDziennika, strona_salda: str) -> Decimal:
    if not strona.wiersze:
        return strona.przeniesiona_wn if strona_salda == "wn" else strona.przeniesiona_ma
    ostatni = strona.wiersze[-1]
    return ostatni.obroty_wn_narastajaco if strona_salda == "wn" else ostatni.obroty_ma_narastajaco


def wiersze_dziennika(conn: sqlite3.Connection, okres: OkresObrotowy) -> list[WierszDziennika]:
    """Zapisy okresu w kolejności numerów dekretów, z sumami narastającymi.

    Zapytanie bierze te same statusy co zestawienie (`STATUSY_W_KSIEGACH`),
    a obroty liczy tak samo: bilans otwarcia i jego storno nie wchodzą do
    obrotów, bo zestawienie też ich tam nie liczy."""
    conn.row_factory = sqlite3.Row
    statusy = ", ".join("?" for _ in STATUSY_W_KSIEGACH)
    rzedy = conn.execute(
        f"""
        SELECT nr_d.nr AS numer, d.data_operacji, d.data_zaksiegowania, d.rodzaj,
               d.osoba_odpowiedzialna, dd.typ_dowodu, d.wykaz_dowodow,
               d.opis AS opis_dekretu,
               COALESCE(dk.numer_dokumentu, dd.numer_dowodu) AS numer_dowodu,
               COALESCE(dk.data_dokumentu, dd.data_dowodu) AS data_dowodu,
               z.konto_numer, z.strona, z.kwota_grosze, z.opis AS opis_zapisu
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          {nr_w_dzienniku_join('d')}
          JOIN dekret_dowod AS dd ON dd.dekret_id = d.id
          LEFT JOIN dokument AS dk ON dk.id = d.dokument_id
         WHERE d.okres_id = ? AND d.status IN ({statusy})
         ORDER BY d.data_zaksiegowania, d.numer, z.lp
        """,
        (okres.id, *STATUSY_W_KSIEGACH),
    ).fetchall()

    wiersze: list[WierszDziennika] = []
    wn = Decimal("0")
    ma = Decimal("0")
    for r in rzedy:
        kwota = z_groszy(int(r["kwota_grosze"]))
        bilans_otwarcia = r["rodzaj"] == "bilans_otwarcia"
        if not bilans_otwarcia:
            if r["strona"] == "Wn":
                wn += kwota
            else:
                ma += kwota
        wiersze.append(
            WierszDziennika(
                numer_dekretu=None if r["numer"] is None else int(r["numer"]),
                data_operacji=date.fromisoformat(str(r["data_operacji"])),
                data_zaksiegowania=date.fromisoformat(str(r["data_zaksiegowania"])),
                konto_numer=str(r["konto_numer"]),
                strona="Wn" if r["strona"] == "Wn" else "Ma",
                kwota=kwota,
                opis=str(r["opis_dekretu"]),
                osoba_odpowiedzialna=None if r["osoba_odpowiedzialna"] is None else str(r["osoba_odpowiedzialna"]),
                typ_dowodu=None if r["typ_dowodu"] is None else str(r["typ_dowodu"]),
                bilans_otwarcia=bilans_otwarcia,
                obroty_wn_narastajaco=wn,
                obroty_ma_narastajaco=ma,
                numer_dowodu=None if r["numer_dowodu"] is None else str(r["numer_dowodu"]),
                data_dowodu=None if r["data_dowodu"] is None else str(r["data_dowodu"]),
                wykaz_dowodow=None if r["wykaz_dowodow"] is None else str(r["wykaz_dowodow"]),
            )
        )
    return wiersze


def przygotuj_wydruk_dziennika(
    wiersze: list[WierszDziennika],
    *,
    okres: OkresObrotowy,
    nazwa_jednostki: str,
    nazwa_programu: str,
    data_sporzadzenia: date,
) -> WydrukDziennika:
    """Dzieli zapisy na strony po `WIERSZY_NA_STRONIE`.

    Każda strona niesie sumę przeniesioną z poprzedniej, więc suma ciągła
    nie zależy od tego, gdzie kończy się strona. Pusty okres daje jedną pustą
    stronę, bo wydruk bez strony nie ma pierwszej ani ostatniej."""
    strony: list[StronaDziennika] = []
    przeniesiona_wn = Decimal("0")
    przeniesiona_ma = Decimal("0")
    for start in range(0, max(len(wiersze), 1), WIERSZY_NA_STRONIE):
        porcja = tuple(wiersze[start : start + WIERSZY_NA_STRONIE])
        strony.append(
            StronaDziennika(
                numer=len(strony) + 1,
                wiersze=porcja,
                przeniesiona_wn=przeniesiona_wn,
                przeniesiona_ma=przeniesiona_ma,
            )
        )
        if porcja:
            przeniesiona_wn = porcja[-1].obroty_wn_narastajaco
            przeniesiona_ma = porcja[-1].obroty_ma_narastajaco
    return WydrukDziennika(
        okres=okres,
        nazwa_jednostki=nazwa_jednostki,
        nazwa_programu=nazwa_programu,
        data_sporzadzenia=data_sporzadzenia,
        strony=tuple(strony),
    )


def tekst_wydruku_dziennika(wydruk: WydrukDziennika) -> str:
    """Wydruk tekstowy: strony rozdzielone znakiem nowej strony (\\f).

    Oznaczenia z art. 13 ust. 4 (nazwa jednostki, rodzaj księgi, nazwa
    programu, rok obrotowy i okres, data sporządzenia) są na każdej stronie,
    bo strona wydrukowana osobno ma się obronić sama."""
    okres = wydruk.okres
    liczba_stron = len(wydruk.strony)
    bloki: list[str] = []
    for strona in wydruk.strony:
        linie = [
            wydruk.nazwa_jednostki,
            f"Dziennik, rok obrotowy „{okres.nazwa}”, "
            f"okres {okres.data_od.isoformat()} do {okres.data_do.isoformat()}",
            f"Program: {wydruk.nazwa_programu}. Data sporządzenia: {wydruk.data_sporzadzenia.isoformat()}",
        ]
        znacznik = ""
        if strona.pierwsza:
            znacznik += ", pierwsza strona"
        if strona.numer == liczba_stron:
            znacznik += ", ostatnia strona"
        linie.append(f"Strona {strona.numer} z {liczba_stron}{znacznik}")
        linie.append(
            f"Suma przeniesiona z poprzedniej strony: Wn {_kwota(strona.przeniesiona_wn)}, "
            f"Ma {_kwota(strona.przeniesiona_ma)}"
        )
        linie.append(
            "nr dekretu | data operacji | data zaksięgowania | konto | strona | kwota | "
            "opis | osoba odpowiedzialna | typ dowodu | numer dowodu | data dowodu | "
            "wykaz dowodów | obroty Wn narastająco | obroty Ma narastająco"
        )
        for w in strona.wiersze:
            osoba = "" if w.osoba_odpowiedzialna is None else w.osoba_odpowiedzialna
            dowod = "" if w.typ_dowodu is None else w.typ_dowodu
            numer_dowodu = "" if w.numer_dowodu is None else w.numer_dowodu
            data_dowodu = "" if w.data_dowodu is None else w.data_dowodu
            # Wykaz zbiorczy bywa wieloliniowy; wiersz wydruku ma zostać jednym wierszem.
            wykaz = "" if w.wykaz_dowodow is None else " ".join(w.wykaz_dowodow.split())
            linie.append(
                f"{'-' if w.numer_dekretu is None else w.numer_dekretu} | {w.data_operacji.isoformat()} | "
                f"{w.data_zaksiegowania.isoformat()} | {w.konto_numer} | {w.strona} | "
                f"{_kwota(w.kwota)} | {w.opis} | {osoba} | {dowod} | "
                f"{numer_dowodu} | {data_dowodu} | {wykaz} | "
                f"{_kwota(w.obroty_wn_narastajaco)} | {_kwota(w.obroty_ma_narastajaco)}"
            )
        wn = _suma_strony(strona, "wn")
        ma = _suma_strony(strona, "ma")
        if strona.numer == liczba_stron:
            linie.append(
                f"Suma ciągła za rok obrotowy: obroty Wn {_kwota(wn)}, Ma {_kwota(ma)}"
            )
        else:
            linie.append(f"Suma przenoszona na następną stronę: Wn {_kwota(wn)}, Ma {_kwota(ma)}")
        bloki.append("\n".join(linie) + "\n")
    return "\f".join(bloki)


def eksportuj_wydruk_dziennika(wydruk: WydrukDziennika, sciezka: Path) -> Path:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        f.write(tekst_wydruku_dziennika(wydruk))
    return sciezka


def nazwa_pliku_wydruku_dziennika(okres: OkresObrotowy) -> str:
    return f"dziennik-{okres.data_od.isoformat()}_{okres.data_do.isoformat()}.txt"
