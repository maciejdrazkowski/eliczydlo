"""Zestawienie obrotów i sald — jedyna kontrola, na której stoi odbiór
całego toru ksiąg.

## Co to jest i dlaczego ma podwójną kontrolę

Zestawienie ma dla każdego konta sześć liczb: bilans otwarcia, obroty Wn i Ma
narastająco od początku roku, saldo końcowe oraz obroty samego miesiąca `na_dzien`
(UoR art. 18 ust. 1 pkt 2 wymaga obu rodzajów obrotów). Suma każdej z tych kolumn po
WSZYSTKICH kontach musi się domykać parami:

* suma obrotów Wn = suma obrotów Ma,
* suma sald Wn = suma sald Ma,
* suma bilansów otwarcia Wn = suma bilansów otwarcia Ma.

Te równości nie są tu sprawdzane „na wszelki wypadek". Wynikają z tego,
że każdy zatwierdzony dekret ma sumę Wn równą sumie Ma — więc jeżeli
któraś z nich nie zachodzi, to znaczy, że coś ominęło zatwierdzenie
(ręczny SQL) albo że ten moduł liczy źle. Jedno i drugie jest awarią,
której nie wolno pokazać jako liczby; dlatego `sprawdz` ODMAWIA,
a nie ostrzega.

Trzy kontrole zamiast jednej, bo każda łapie co innego: obroty łapią
błąd w ruchach okresu, salda łapią błąd w przenoszeniu bilansu otwarcia,
a bilans otwarcia łapie błąd w granicy okresu — czyli w tym jednym
miejscu, w którym data operacji decyduje, po której stronie granicy
kwota wyląduje.

## Znak, storno i obroty, których nigdy nie było

Obroty sumują kwoty ZE ZNAKIEM. Storno czerwone dokłada
kwotę ujemną po tej samej stronie, więc dekret w pełni stornowany
zostawia po sobie obroty zerowe. Storno czarne — zapis odwrotny po
stronie przeciwnej — dałoby w tym samym miejscu obroty podwójne po obu
stronach, formalnie zbilansowane i całkowicie zmyślone. To jest powód,
dla którego storna czarnego nie ma w tym programie jako ścieżki, i to
jest liczba, na której ten powód widać.

## Bilans otwarcia to SALDO, nie obroty sprzed okresu

`bo_wn`/`bo_ma` powstają z NETTA ruchów sprzed początku okresu, a nie z
ich sum po stronach. Konto, na którym w poprzednim roku było milion
obrotu i zero salda, wchodzi w nowy okres z zerem — inaczej zestawienie
niosłoby historię, której okres nie dotyczy, a suma bilansów otwarcia i
tak by się zgadzała, więc błąd byłby niewidoczny.

## Pierwszy okres spółki: dekret otwarcia po stronie BO, nie obrotów

Granica okresu wystarcza za rozdzielenie bilansu otwarcia od obrotów
wszędzie POZA pierwszym okresem, bo tylko tam nie ma czego przenieść:
przed pierwszym dniem istnienia spółki nie ma ani jednego zapisu. Salda
startowe wnosi wtedy DEKRET OTWARCIA (`ksiegi.bilans_otwarcia`,
migracja 0035), datowany pierwszym dniem okresu — a więc leżący po
stronie obrotów, gdyby liczyła go sama data.

Dlatego zapytanie pyta o dwie rzeczy naraz: o datę operacji ORAZ o
`dekret.rodzaj`. Bez tego zestawienie za pierwszy rok pokazywałoby
kapitał zakładowy jako obrót konta 800 i bilans otwarcia pusty — dwie
liczby nieprawdziwe przy sumach, które nadal się domykają, bo dekret
otwarcia jest zbilansowany jak każdy inny. Rozstrzygnięcie „dekret
otwarcia zamiast konta technicznego 013" i jego uzasadnienie są w
nagłówku migracji 0035, sekcja (B).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.ksiegi.model import (
    STATUSY_W_KSIEGACH,
    OkresObrotowy,
    konto_syntetyczne,
    okres_dla_daty,
    z_groszy,
)

_ZERO = Decimal("0")
_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)


@dataclass(frozen=True)
class WierszZestawienia:
    """Jedno konto w zestawieniu.

    Konto analityczne ma saldo po jednej stronie albo po żadnej, więc
    druga kolumna jest zerem. Konto syntetyczne zwinięte z analityki może
    mieć saldo po obu stronach (persaldo dwustronne). Rozbicie na dwie kolumny
    istnieje po to, żeby dało się zsumować pionowo i porównać sumy —
    czyli wyłącznie po to, po co robi się zestawienie obrotów i sald."""

    konto_numer: str
    konto_nazwa: str
    bo_wn: Decimal
    bo_ma: Decimal
    obroty_wn: Decimal
    obroty_ma: Decimal
    saldo_wn: Decimal
    saldo_ma: Decimal
    #: Obroty samego okresu sprawozdawczego (od `ZestawienieObrotowISald.od_okresu_sprawozdawczego`
    #: do dnia zestawienia), obok narastających od początku roku w `obroty_wn`/`obroty_ma`.
    obroty_wn_okres: Decimal
    obroty_ma_okres: Decimal

    @property
    def saldo(self) -> Decimal:
        """Saldo ze znakiem: dodatnie = Wn, ujemne = Ma. To ta sama
        liczba, którą oddaje `ksiega_glowna.saldo_konta` — i na tej
        równości stoi kotwica: saldo narastające ostatniego wiersza
        księgi konta ma się zgadzać z tą wartością."""
        return self.saldo_wn - self.saldo_ma


@dataclass(frozen=True)
class ZestawienieObrotowISald:
    okres: OkresObrotowy
    od: date
    na_dzien: date
    #: Początek okresu sprawozdawczego, za który są obroty miesiąca: pierwszy dzień miesiąca
    #: `na_dzien`, a w pierwszym miesiącu roku obrotowego nie wcześniej niż jego początek.
    od_okresu_sprawozdawczego: date
    #: Zapisy analityki doliczone do kont syntetycznych. Wybór, nie
    #: domyślne zachowanie — patrz `zestawienie`.
    syntetycznie: bool
    wiersze: tuple[WierszZestawienia, ...]
    #: Zdanie dla człowieka, gdy poprzedni okres nie jest zamknięty. Liczby go nie zmieniają.
    ostrzezenie: str | None = None

    def _suma(self, pole: str) -> Decimal:
        return sum((getattr(w, pole) for w in self.wiersze), start=_ZERO)

    @property
    def suma_bo_wn(self) -> Decimal:
        return self._suma("bo_wn")

    @property
    def suma_bo_ma(self) -> Decimal:
        return self._suma("bo_ma")

    @property
    def suma_obrotow_wn(self) -> Decimal:
        return self._suma("obroty_wn")

    @property
    def suma_obrotow_ma(self) -> Decimal:
        return self._suma("obroty_ma")

    @property
    def suma_obrotow_okres_wn(self) -> Decimal:
        return self._suma("obroty_wn_okres")

    @property
    def suma_obrotow_okres_ma(self) -> Decimal:
        return self._suma("obroty_ma_okres")

    @property
    def suma_sald_wn(self) -> Decimal:
        return self._suma("saldo_wn")

    @property
    def suma_sald_ma(self) -> Decimal:
        return self._suma("saldo_ma")

    @property
    def zgadza_sie(self) -> bool:
        """Wszystkie trzy kontrole naraz. Właściwość, a nie metoda, bo
        jest pytaniem o stan, a nie czynnością — i bo ekran ma prawo o
        nią zapytać bez ryzyka, że dostanie wyjątek zamiast widoku."""
        return (
            self.suma_bo_wn == self.suma_bo_ma
            and self.suma_obrotow_wn == self.suma_obrotow_ma
            and self.suma_obrotow_okres_wn == self.suma_obrotow_okres_ma
            and self.suma_sald_wn == self.suma_sald_ma
        )

    def sprawdz(self) -> None:
        """Odmawia, gdy któraś z trzech kontroli nie przechodzi.

        Komunikat wymienia WSZYSTKIE niezgodne pary, nie pierwszą z
        brzegu: różnica w obrotach i różnica w saldach mają różne
        przyczyny, a naprawianie ich po jednej, z ponownym biegiem
        między poprawkami, jest dokładnie tym, co zamienia jedną awarię
        w trzy."""
        rozbiezne: list[str] = []
        if self.suma_bo_wn != self.suma_bo_ma:
            rozbiezne.append(
                f"bilanse otwarcia: Wn {self.suma_bo_wn} ≠ Ma {self.suma_bo_ma} "
                f"(różnica {self.suma_bo_wn - self.suma_bo_ma})"
            )
        if self.suma_obrotow_wn != self.suma_obrotow_ma:
            rozbiezne.append(
                f"obroty okresu: Wn {self.suma_obrotow_wn} ≠ Ma "
                f"{self.suma_obrotow_ma} "
                f"(różnica {self.suma_obrotow_wn - self.suma_obrotow_ma})"
            )
        if self.suma_obrotow_okres_wn != self.suma_obrotow_okres_ma:
            rozbiezne.append(
                f"obroty okresu sprawozdawczego: Wn {self.suma_obrotow_okres_wn} ≠ Ma "
                f"{self.suma_obrotow_okres_ma} "
                f"(różnica {self.suma_obrotow_okres_wn - self.suma_obrotow_okres_ma})"
            )
        if self.suma_sald_wn != self.suma_sald_ma:
            rozbiezne.append(
                f"salda: Wn {self.suma_sald_wn} ≠ Ma {self.suma_sald_ma} "
                f"(różnica {self.suma_sald_wn - self.suma_sald_ma})"
            )
        if rozbiezne:
            raise KsiegiError(
                "Zestawienie obrotów i sald się nie domyka — "
                + "; ".join(rozbiezne)
                + ". Każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, więc "
                "ta różnica nie może pochodzić z poprawnie zaksięgowanego "
                "dokumentu: albo kwota trafiła do bazy z pominięciem "
                "zatwierdzenia dekretu (ręczny SQL), albo odczyt liczy źle. "
                "To nie jest stan do poprawienia wpisem.", kod="ksiegi.zestawienie_niezgodne"
            )


def zestawienie(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    na_dzien: date | None = None,
    syntetycznie: bool = False,
) -> ZestawienieObrotowISald:
    """Zestawienie obrotów i sald okresu, opcjonalnie na dzień w środku.

    W zestawieniu są konta, na których COKOLWIEK się działo do
    `na_dzien` włącznie — także te, które w samym okresie nie mają
    ruchu, ale wchodzą w niego z saldem. Konto z założeń, na którym nigdy
    nic nie zaksięgowano, nie jest wypisywane: wiersz z sześcioma zerami
    nie niesie informacji, a w planie liczącym kilkadziesiąt kont
    zasłania te, które ją niosą.

    `syntetycznie=True` dolicza analitykę do kont syntetycznych. Obie
    postacie mają te same sumy kolumn — zwijanie analityki nie może
    zmienić żadnej z trzech kontroli i to jest własność, którą warto
    sprawdzić testem, bo jej złamanie byłoby ciche.
    """
    koniec = okres.data_do if na_dzien is None else na_dzien
    if koniec < okres.data_od or koniec > okres.data_do:
        raise NieprawidloweDaneError(
            f"Dzień {koniec.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()}–"
            f"{okres.data_do.isoformat()}). Zestawienie obrotów i sald "
            "liczone jest zawsze wewnątrz jednego okresu — okres jest tym, "
            "co rozdziela bilans otwarcia od obrotów.",
            kod="ksiegi.data_poza_okresem",
        )

    od_sprawozdawczy = max(date(koniec.year, koniec.month, 1), okres.data_od)

    conn.row_factory = sqlite3.Row
    surowe = conn.execute(
        f"""
        SELECT
            z.konto_numer AS konto_numer,
            -- Dwie gałęzie niżej są ROZŁĄCZNE i wyczerpujące: każdy zapis
            -- wpada dokładnie do jednej. Zapis dekretu otwarcia idzie do
            -- bilansu otwarcia niezależnie od daty — patrz docstring
            -- modułu, sekcja o pierwszym okresie spółki.
            COALESCE(SUM(CASE
                WHEN d.data_operacji < ? OR d.rodzaj = 'bilans_otwarcia'
                THEN (CASE z.strona WHEN 'Wn' THEN z.kwota_grosze ELSE -z.kwota_grosze END)
                ELSE 0 END), 0) AS bo_g,
            COALESCE(SUM(CASE
                WHEN d.data_operacji >= ? AND d.rodzaj <> 'bilans_otwarcia'
                     AND z.strona = 'Wn'
                THEN z.kwota_grosze ELSE 0 END), 0) AS obroty_wn_g,
            COALESCE(SUM(CASE
                WHEN d.data_operacji >= ? AND d.rodzaj <> 'bilans_otwarcia'
                     AND z.strona = 'Ma'
                THEN z.kwota_grosze ELSE 0 END), 0) AS obroty_ma_g,
            COALESCE(SUM(CASE
                WHEN d.data_operacji >= ? AND d.rodzaj <> 'bilans_otwarcia'
                     AND z.strona = 'Wn'
                THEN z.kwota_grosze ELSE 0 END), 0) AS okres_wn_g,
            COALESCE(SUM(CASE
                WHEN d.data_operacji >= ? AND d.rodzaj <> 'bilans_otwarcia'
                     AND z.strona = 'Ma'
                THEN z.kwota_grosze ELSE 0 END), 0) AS okres_ma_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE d.status IN ({_STATUSY_SQL})
           AND d.data_operacji <= ?
         GROUP BY z.konto_numer
         ORDER BY z.konto_numer
        """,
        (
            okres.data_od.isoformat(),
            okres.data_od.isoformat(),
            okres.data_od.isoformat(),
            od_sprawozdawczy.isoformat(),
            od_sprawozdawczy.isoformat(),
            *STATUSY_W_KSIEGACH,
            koniec.isoformat(),
        ),
    ).fetchall()

    nazwy = {
        str(w["numer"]): str(w["nazwa"])
        for w in conn.execute("SELECT numer, nazwa FROM konto").fetchall()
    }

    # Grosze, nie `Decimal` — sumowanie analityki musi być dokładne, a
    # `int` nie ma sposobu, żeby nie było. Salda i BO liczy się per konto
    # analityczne, a dopiero potem sumuje po stronach: saldo Wn jednego
    # kontrahenta nie kompensuje salda Ma drugiego (UoR art. 7 ust. 3).
    # Zwinięte konto syntetyczne może więc mieć saldo po obu stronach.
    zebrane: dict[str, list[int]] = {}
    for w in surowe:
        klucz = (
            konto_syntetyczne(str(w["konto_numer"]))
            if syntetycznie
            else str(w["konto_numer"])
        )
        bo_g = int(w["bo_g"])
        obroty_wn_g = int(w["obroty_wn_g"])
        obroty_ma_g = int(w["obroty_ma_g"])
        saldo_g = bo_g + obroty_wn_g - obroty_ma_g
        biezace = zebrane.setdefault(klucz, [0, 0, 0, 0, 0, 0, 0, 0])
        biezace[0] += max(bo_g, 0)
        biezace[1] += max(-bo_g, 0)
        biezace[2] += obroty_wn_g
        biezace[3] += obroty_ma_g
        biezace[4] += max(saldo_g, 0)
        biezace[5] += max(-saldo_g, 0)
        biezace[6] += int(w["okres_wn_g"])
        biezace[7] += int(w["okres_ma_g"])

    wiersze: list[WierszZestawienia] = []
    for numer in sorted(zebrane):
        bo_wn_g, bo_ma_g, obroty_wn_g, obroty_ma_g, saldo_wn_g, saldo_ma_g, okres_wn_g, okres_ma_g = zebrane[numer]
        wiersze.append(
            WierszZestawienia(
                konto_numer=numer,
                konto_nazwa=nazwy.get(numer, ""),
                bo_wn=z_groszy(bo_wn_g),
                bo_ma=z_groszy(bo_ma_g),
                obroty_wn=z_groszy(obroty_wn_g),
                obroty_ma=z_groszy(obroty_ma_g),
                saldo_wn=z_groszy(saldo_wn_g),
                saldo_ma=z_groszy(saldo_ma_g),
                obroty_wn_okres=z_groszy(okres_wn_g),
                obroty_ma_okres=z_groszy(okres_ma_g),
            )
        )

    poprzedni = okres_dla_daty(conn, okres.data_od - timedelta(days=1))
    ostrzezenie = None
    if poprzedni is not None and poprzedni.status != "zamkniety":
        ostrzezenie = (
            f"Okres „{poprzedni.nazwa}” nie jest zamknięty. Bilans otwarcia niesie wtedy "
            "saldo kont wynikowych z tamtego roku, bo wynik nie został przeniesiony "
            "zamknięciem okresu."
        )

    return ZestawienieObrotowISald(
        okres=okres,
        od=okres.data_od,
        na_dzien=koniec,
        od_okresu_sprawozdawczego=od_sprawozdawczy,
        syntetycznie=syntetycznie,
        wiersze=tuple(wiersze),
        ostrzezenie=ostrzezenie,
    )
