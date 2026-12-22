"""Zmiana stawki amortyzacyjnej na rok podatkowy (art. 22i ust. 9 ustawy o PIT,
art. 16i ust. 9 ustawy o CIT, DU/2026/1585 art. 1 pkt 9 i art. 2 pkt 8).

Stawka bazowa zostaje na `srodek_trwaly`, a wyjątki na konkretny rok leżą w
`srodek_stawka_roku` (migracja 0126). Ten moduł jest wspólny dla toru KPiR i toru
ksiąg rachunkowych, więc nie importuje żadnego z nich. Wykaz stawek po KŚT i terminy
składa wołający; tu sprawdza się same reguły zmiany i liczy plan odpisów: liniowy, degresywny
i jednorazowy (`rozklad_metody`).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.podatki import rejestr_regul

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")
_JEDEN = Decimal("1")
_DWANASCIE = Decimal("12")

#: Zabezpieczenie przed pętlą planu: przy stawce ułamkowej plan liniowy może się
#: ciągnąć bardzo długo, więc powyżej tej liczby miesięcy program przerywa.
MAKS_MIESIECY_PLANU = 1200

#: Wskazuje miesiąc ('RRRR-MM'), za który odpis się nie dokonuje (zawieszenie, art. 22c pkt 5 ustawy o PIT).
#: Wołający podaje go tylko dla miesięcy, które mają być pominięte w planie.
PominMiesiac = Callable[[str], bool]


@dataclass(frozen=True)
class PodstawaPodwyzszenia:
    """Jeden z przypadków podwyższenia z art. 22i ust. 2 (CIT: art. 16i ust. 2)."""

    #: Klucz współczynnika w rejestrze reguł.
    klucz_wspolczynnika: str
    #: Pierwsze znaki symbolu KŚT (grupa), których dotyczy przypadek.
    grupy_kst: tuple[str, ...]
    opis: str


#: Przypadki podwyższenia. Którego z nich dotyczy składnik, ustala człowiek i podaje
#: go przy zmianie: program nie zna sposobu używania składnika, więc nie zgaduje.
PODSTAWY_PODWYZSZENIA: dict[str, PodstawaPodwyzszenia] = {
    "budynki_pogorszone": PodstawaPodwyzszenia(
        rejestr_regul.AMORT_PODWYZSZENIE_BUDYNKI_POGORSZONE,
        ("1", "2"),
        "budynki i budowle używane w warunkach pogorszonych (art. 22i ust. 2 pkt 1 lit. a)",
    ),
    "budynki_zle": PodstawaPodwyzszenia(
        rejestr_regul.AMORT_PODWYZSZENIE_BUDYNKI_ZLE,
        ("1", "2"),
        "budynki i budowle używane w warunkach złych (art. 22i ust. 2 pkt 1 lit. b)",
    ),
    "intensywne": PodstawaPodwyzszenia(
        rejestr_regul.AMORT_PODWYZSZENIE_INTENSYWNE,
        ("3", "4", "5", "6", "7", "8"),
        "maszyny, urządzenia i środki transportu używane intensywniej (art. 22i ust. 2 pkt 2)",
    ),
    "szybki_postep": PodstawaPodwyzszenia(
        rejestr_regul.AMORT_PODWYZSZENIE_SZYBKI_POSTEP,
        ("4", "5", "6", "8"),
        "maszyny i urządzenia grup 4–6 i 8 w szybkim postępie technicznym (art. 22i ust. 2 pkt 3)",
    ),
}


def stawki_roczne(conn: sqlite3.Connection, srodek_trwaly_id: int) -> dict[int, Decimal]:
    """Rok → stawka dla lat, w których stawka składnika została zmieniona. Pusty słownik,
    gdy zmiany nie było: wtedy każdy rok liczy się ze stawki bazowej."""
    return {
        int(wiersz[0]): Decimal(wiersz[1])
        for wiersz in conn.execute(
            "SELECT rok, stawka FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?",
            (srodek_trwaly_id,),
        ).fetchall()
    }


def odpis_miesieczny(wartosc: Decimal, stawka: Decimal) -> Decimal:
    """Rata miesięczna liniowa: wartość razy stawka roczna, na dwanaście, do grosza."""
    return (wartosc * stawka / _DWANASCIE).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def _miesiace_odpisow(rok: int, miesiac: int, pomin: PominMiesiac | None) -> Iterator[tuple[int, int]]:
    """Kolejne miesiące kalendarzowe od `rok`-`miesiac`, za które odpis się dokonuje: `pomin` wskazuje
    miesiące zawieszone. Okno to `MAKS_MIESIECY_PLANU` miesięcy kalendarzowych, bo zawieszenie bez końca
    nie może dać nieskończonego planu."""
    r, m = rok, miesiac
    for _ in range(MAKS_MIESIECY_PLANU):
        if pomin is None or not pomin(f"{r:04d}-{m:02d}"):
            yield r, m
        r, m = _nastepny_miesiac(r, m)


def _odpisy_roku(rok: int, od_miesiaca: int, pomin: PominMiesiac | None) -> list[int]:
    """Miesiące roku `rok` od `od_miesiaca` do grudnia, w których odpis się dokonuje (bez pominiętych)."""
    return [m for m in range(od_miesiaca, 13) if pomin is None or not pomin(f"{rok:04d}-{m:02d}")]


def rozklad_liniowy(
    wartosc: Decimal,
    stawka: Decimal,
    stawki_lat: Mapping[int, Decimal],
    rok: int,
    miesiac: int,
    do_rozlozenia: Decimal | None = None,
    pomin: PominMiesiac | None = None,
) -> list[tuple[str, Decimal]]:
    """Plan liniowy od miesiąca `rok`-`miesiac`: pary (miesiąc 'RRRR-MM', kwota) aż do
    zrównania sumy z wartością początkową. Miesiące wskazane przez `pomin` (zawieszenie) nie
    dostają raty: pominięta rata nie przechodzi na inny miesiąc, tylko zostaje w wartości
    i dokonuje się w kolejnych miesiącach, tak jak przy zwykłym rozkładzie.

    Bez zmiany stawki każdy miesiąc to rata `wartość × stawka / 12`, zaokrąglona do
    grosza, a ostatnia rata jest resztą: suma odpisów nie przekracza wartości początkowej
    (art. 22h ust. 1 pkt 1). W roku, którego stawka została zmieniona (`stawki_lat`),
    rata liczy się z tej stawki, a ostatni odpis roku wyrównuje rok do odpisu rocznego
    `wartość × stawka roku × n / 12`, gdzie n to liczba miesięcy roku, za które odpis się
    dokonuje (bez zawieszonych). Dzięki temu odpis roku zmienionej stawki jest dokładnie
    tą kwotą, którą wynika z przepisu.

    `do_rozlozenia` to kwota, którą trzeba jeszcze rozłożyć od tego miesiąca (po odpisach
    już zaksięgowanych). Rata nadal liczy się od wartości początkowej, bo tak stanowi
    stawka, a nie od reszty. Bez `stawki_lat`, bo to wyrównanie grudniowe zakłada pełną
    wartość początkową.
    """
    if do_rozlozenia is not None and stawki_lat:
        raise ValueError("Rozkład od reszty nie łączy się ze zmianą stawki na rok.")
    wynik: list[tuple[str, Decimal]] = []
    pozostalo = wartosc if do_rozlozenia is None else do_rozlozenia
    odpisy_lat: dict[int, list[int]] = {}
    for r, m in _miesiace_odpisow(rok, miesiac, pomin):
        if pozostalo <= _ZERO:
            break
        zmieniona = r in stawki_lat
        stawka_roku = stawki_lat[r] if zmieniona else stawka
        rata = odpis_miesieczny(wartosc, stawka_roku)
        if rata <= _ZERO:
            break
        kwota = rata
        if zmieniona:
            if r not in odpisy_lat:
                odpisy_lat[r] = _odpisy_roku(r, miesiac if r == rok else 1, pomin)
            miesiace_roku = odpisy_lat[r]
            if m == miesiace_roku[-1]:
                n = len(miesiace_roku)
                roczna = (wartosc * stawka_roku * Decimal(n) / _DWANASCIE).quantize(
                    _GROSZ, rounding=ROUND_HALF_UP
                )
                kwota = roczna - rata * (n - 1)
        kwota = min(kwota, pozostalo)
        wynik.append((f"{r:04d}-{m:02d}", kwota))
        pozostalo -= kwota
    if pozostalo > _ZERO and len(wynik) >= MAKS_MIESIECY_PLANU:
        raise PodatkiError("Plan odpisów nie zbiega się w rozsądnym okresie.", kod="podatki.plan_niezbiezny")
    return wynik


def _podziel_rok(total: Decimal, miesiace: int) -> list[Decimal]:
    """Rozdziela kwotę roczną na miesiące roku: równo, z groszową resztą w ostatnim, żeby
    suma odpisów roku była dokładnie równa kwocie roku."""
    baza = (total / miesiace).quantize(_GROSZ, rounding=ROUND_DOWN)
    return [baza] * (miesiace - 1) + [total - baza * (miesiace - 1)]


def rozklad_degresywny(
    wartosc: Decimal,
    stawka: Decimal,
    rok: int,
    miesiac: int,
    klucz_wspolczynnika: str,
    pomin: PominMiesiac | None = None,
) -> list[tuple[str, Decimal]]:
    """Odpisy degresywne (art. 22k ust. 1 ustawy o PIT albo art. 16k ust. 1 ustawy o CIT). Pierwszy rok podatkowy: stawka
    razy współczynnik z rejestru (2,0) od wartości początkowej. Kolejne lata: ta sama
    stawka razy współczynnik, ale od wartości pozostałej, czyli wartości początkowej
    pomniejszonej o dotychczasowe odpisy. Gdy ta kwota spadnie poniżej odpisu liniowego
    (wartość początkowa razy stawka, ta sama definicja co `odpis_miesieczny`), odpisy są
    liniowe do zrównania. Ta sama funkcja liczy plan KPiR i plan podatkowy spółki; wołający
    podaje klucz współczynnika swojego podatku.

    Roczna kwota dotyczy miesięcy roku, za które odpis się dokonuje (bez zawieszonych, `pomin`):
    rok dostaje `roczna × n / 12`, gdzie n to liczba takich miesięcy, a niedokonana część zostaje
    w wartości pozostałej. Pierwszym rokiem jest pierwszy rok z odpisem, więc rok całkowicie
    zawieszony nie zużywa współczynnika."""
    wspolczynnik = rejestr_regul.wartosc(klucz_wspolczynnika, date(rok, 1, 1))
    liniowa_roczna = wartosc * stawka
    wynik: list[tuple[str, Decimal]] = []
    pozostalo = wartosc
    pierwszy_rok = True
    liniowo = False
    kalendarz = 0
    r, m_od = rok, miesiac
    while pozostalo > _ZERO and kalendarz < MAKS_MIESIECY_PLANU:
        miesiace_kal = list(range(m_od, 13))[: MAKS_MIESIECY_PLANU - kalendarz]
        kalendarz += len(miesiace_kal)
        miesiace = [m for m in miesiace_kal if pomin is None or not pomin(f"{r:04d}-{m:02d}")]
        if miesiace:
            n = len(miesiace)
            if pierwszy_rok:
                roczna = wartosc * stawka * wspolczynnik
            elif liniowo or pozostalo * stawka * wspolczynnik < liniowa_roczna:
                liniowo = True
                roczna = liniowa_roczna
            else:
                roczna = pozostalo * stawka * wspolczynnik
            total = min(pozostalo, (roczna * n / 12).quantize(_GROSZ, rounding=ROUND_HALF_UP))
            for m, kwota in zip(miesiace, _podziel_rok(total, n)):
                wynik.append((f"{r:04d}-{m:02d}", kwota))
            pozostalo -= total
            pierwszy_rok = False
        r, m_od = r + 1, 1
    if pozostalo > _ZERO and len(wynik) >= MAKS_MIESIECY_PLANU:
        raise PodatkiError("Plan odpisów nie zbiega się w rozsądnym okresie.", kod="podatki.plan_niezbiezny")
    return wynik


def rozklad_metody(
    metoda: str,
    wartosc: Decimal,
    stawka: Decimal,
    stawki_lat: Mapping[int, Decimal],
    rok: int,
    miesiac: int,
    klucz_wspolczynnika: str,
    pomin: PominMiesiac | None = None,
) -> list[tuple[str, Decimal]]:
    """Plan odpisów podatkowych według metody z ewidencji, od miesiąca `rok`-`miesiac`.

    Miesiąc pierwszego odpisu podaje wołający, bo dla jednorazowego jest inny niż dla
    pozostałych metod. Jednorazowy odpis to jedna kwota: cała wartość początkowa w pierwszym
    miesiącu, za który odpis się dokonuje (zawieszony miesiąc przechodzi dalej). Stawki zmienione na
    rok dotyczą tylko metody liniowej. `klucz_wspolczynnika` wskazuje wołający, bo PIT (art. 22k) i CIT
    (art. 16k) mają osobne reguły współczynnika. `pomin` (zawieszenie) działa we wszystkich metodach."""
    if metoda == "liniowa":
        return rozklad_liniowy(wartosc, stawka, stawki_lat, rok, miesiac, pomin=pomin)
    if metoda == "degresywna":
        return rozklad_degresywny(wartosc, stawka, rok, miesiac, klucz_wspolczynnika, pomin=pomin)
    if metoda == "jednorazowa":
        for r, m in _miesiace_odpisow(rok, miesiac, pomin):
            return [(f"{r:04d}-{m:02d}", wartosc)]
        return []
    raise PodatkiError(f"Nieznana metoda amortyzacji {metoda!r}.", kod="podatki.metoda_nieznana")


def _pierwszy_rok_zmiany() -> int:
    """Rok, od którego przepis pozwala zmieniać stawkę na rok (wartość reguły, bez
    zależności od dnia: reguła obowiązuje od 2026, a odmowa ma działać także wcześniej)."""
    return int(next(r.wartosc for r in rejestr_regul.REGULY if r.klucz == rejestr_regul.AMORT_ZMIANA_STAWKI_OD_ROKU))


def sprawdz_rok(rok: int) -> None:
    """Odmawia roku sprzed przepisu. Wołający robi to pierwszy, zanim sięgnie po Wykaz."""
    pierwszy = _pierwszy_rok_zmiany()
    if rok < pierwszy:
        raise PodatkiError(
            f"Zmiana stawki na rok {rok} nie jest objęta art. 22i ust. 9 ustawy o PIT "
            f"(ani art. 16i ust. 9 ustawy o CIT): przepis obowiązuje od dochodów za "
            f"{pierwszy} rok. Za wcześniejsze lata stawki zmienia się "
            "według art. 22i ust. 3–5, czyli od miesiąca zdarzenia albo od 1 stycznia "
            "następnego roku; tego polecenie nie robi.",
            kod="podatki.zmiana_stawki_przed_przepisem",
        )


def sprawdz_zmiane(
    *,
    rok: int,
    stawka: Decimal,
    podstawa: str | None,
    stawka_wykazu: Decimal,
    stawka_skladnika: Decimal,
    grupa_kst: str,
    wiersz_roku: bool,
    rodzaj_stawki: str | None = None,
) -> None:
    """Odmawia zmiany, która nie mieści się w art. 22i ust. 2–5 i ust. 9.

    `wiersz_roku`: na ten rok stawka jest już zapisana. Wtedy stawka składnika (z Wykazu, a przy
    rodzaju `obnizona` obniżona) to powrót do stawki bazowej (usunięcie wiersza, `usun_zmiane`),
    a nie zmiana bez sensu.

    `stawka_wykazu` to punkt odniesienia podwyższenia i obniżenia: stawka z Wykazu dla KST
    na 1 stycznia roku, a dla wiersza węższego niż rodzaj stawka składnika, jeśli jest jedną ze
    stawek Wykazu dla tego symbolu (`kst_slownik.stawka_do_zmiany_na_rok`). `stawka_skladnika` to stawka zapisana przy
    składniku: musi być równa stawce z Wykazu, bo inaczej składnik nie ma stawki,
    którą ustawa pozwala zmieniać (stawka indywidualna, art. 22j, albo WNiP, art. 22m).
    Rok sprawdza `sprawdz_rok`. `rodzaj_stawki` (migracja 0318): przy `obnizona` stawka składnika jest
    niższa od Wykazu i przepuszczana, a granice podwyższenia liczą się od stawki z Wykazu.
    Przy `indywidualna` zmiana odmawia; przy `None` składnik musi mieć stawkę z Wykazu.
    """
    if rodzaj_stawki == "indywidualna":
        raise PodatkiError(
            "Stawka indywidualna (art. 22j) nie jest objęta zmianą na rok (art. 22i ust. 9).",
            kod="podatki.zmiana_stawki_nie_z_wykazu",
        )
    if rodzaj_stawki == "obnizona":
        if not stawka_skladnika < stawka_wykazu:
            raise PodatkiError(
                f"Stawka składnika ({stawka_skladnika}) nie jest niższa od stawki z Wykazu "
                f"({stawka_wykazu}), więc nie jest obniżona według art. 22i ust. 5.",
                kod="podatki.zmiana_stawki_nie_z_wykazu",
            )
    elif stawka_skladnika != stawka_wykazu:
        raise PodatkiError(
            f"Stawka składnika ({stawka_skladnika}) nie jest stawką z Wykazu dla KŚT "
            f"({stawka_wykazu}), więc składnik nie ma stawki, którą art. 22i ust. 2–5 "
            "pozwala zmieniać. Stawka indywidualna (art. 22j) i stawka WNiP (art. 22m) "
            "nie są objęte zmianą na rok.",
            kod="podatki.zmiana_stawki_nie_z_wykazu",
        )
    if not (_ZERO < stawka <= _JEDEN):
        raise PodatkiError(
            f"Stawka {stawka} jest poza przedziałem (0, 1]. Stawka jest ułamkiem rocznym: "
            "0.20 znaczy 20 % rocznie.",
            kod="podatki.zmiana_stawki_poza_granicami",
        )
    if stawka == stawka_skladnika:
        bazowa = "z Wykazu" if stawka == stawka_wykazu else "składnika"
        if not wiersz_roku:
            raise PodatkiError(
                f"Stawka {stawka} jest już stawką {bazowa}, więc nie ma czego zmieniać.",
                kod="podatki.zmiana_stawki_bez_zmiany",
            )
        if podstawa is not None:
            raise PodatkiError(
                f"Powrót do stawki {bazowa} nie podaje przypadku podwyższenia: wpis na ten rok "
                "zostaje usunięty, a nie zmieniony.",
                kod="podatki.zmiana_stawki_podstawa_przy_wykazie",
            )
        return
    # Powrót do stawki z Wykazu albo niżej nie jest podwyższeniem: nie wymaga przypadku z ust. 2.
    if stawka <= stawka_wykazu:
        if podstawa is not None:
            raise PodatkiError(
                "Przy obniżeniu stawki nie podaje się przypadku podwyższenia: obniżenie "
                "z art. 22i ust. 5 nie ma współczynnika.",
                kod="podatki.zmiana_stawki_podstawa_przy_obnizeniu",
            )
        return
    # Podwyższenie: potrzebny jest przypadek z ust. 2 pasujący do grupy KŚT i współczynnik.
    if podstawa is None or podstawa not in PODSTAWY_PODWYZSZENIA:
        raise PodatkiError(
            "Podwyższenie stawki wymaga przypadku z art. 22i ust. 2: "
            + ", ".join(f"„{k}”" for k in PODSTAWY_PODWYZSZENIA)
            + ". Program nie wybiera przypadku za podatnika.",
            kod="podatki.zmiana_stawki_brak_podstawy",
        )
    przypadek = PODSTAWY_PODWYZSZENIA[podstawa]
    if grupa_kst not in przypadek.grupy_kst:
        raise PodatkiError(
            f"Przypadek „{podstawa}” ({przypadek.opis}) nie dotyczy grupy KŚT {grupa_kst}.",
            kod="podatki.zmiana_stawki_grupa_poza_przypadkiem",
        )
    wspolczynnik = rejestr_regul.wartosc(przypadek.klucz_wspolczynnika, date(rok, 1, 1))
    # Bez zaokrąglenia: granica 14 % × 1,4 = 19,6 % nie może zamienić się w 20 %.
    najwyzsza = stawka_wykazu * wspolczynnik
    if stawka > najwyzsza:
        raise PodatkiError(
            f"Stawka {stawka} przekracza {najwyzsza}: podwyższenie z Wykazu ({stawka_wykazu}) "
            f"współczynnikiem {wspolczynnik} daje najwyżej {najwyzsza} (art. 22i ust. 2).",
            kod="podatki.zmiana_stawki_poza_granicami",
        )


def usun_zmiane(conn: sqlite3.Connection, *, srodek_trwaly_id: int, rok: int) -> None:
    """Usuwa stawkę zapisaną na rok: składnik wraca za ten rok do swojej stawki bazowej.
    Wpis w dzienniku ze stanem przed. Wołający prowadzi transakcję i sprawdza reguły."""
    przed = conn.execute(
        "SELECT stawka, podstawa FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = ?",
        (srodek_trwaly_id, rok),
    ).fetchone()
    if przed is None:
        raise PodatkiError(
            f"Na {rok} rok nie ma zapisanej stawki, więc nie ma czego usuwać.",
            kod="podatki.zmiana_stawki_bez_zmiany",
        )
    conn.execute(
        "DELETE FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = ?",
        (srodek_trwaly_id, rok),
    )
    core_dziennik.zapisz(
        conn,
        operacja="zmiana_stawki_amortyzacji_na_rok",
        encja="srodek_trwaly",
        encja_id=srodek_trwaly_id,
        dane_przed={"rok": rok, "stawka": przed[0], "podstawa": przed[1]},
        dane_po={"rok": rok, "stawka": None, "podstawa": None},
    )


def zapisz_zmiane(
    conn: sqlite3.Connection,
    *,
    srodek_trwaly_id: int,
    rok: int,
    stawka: Decimal,
    podstawa: str | None,
) -> None:
    """Zapisuje stawkę na rok (zastępuje wcześniejszą za ten rok) i wpis w dzienniku
    ze stanem przed i po. Wołający prowadzi transakcję i sprawdza reguły."""
    przed = conn.execute(
        "SELECT stawka, podstawa FROM srodek_stawka_roku WHERE srodek_trwaly_id = ? AND rok = ?",
        (srodek_trwaly_id, rok),
    ).fetchone()
    conn.execute(
        """
        INSERT INTO srodek_stawka_roku (srodek_trwaly_id, rok, stawka, podstawa)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (srodek_trwaly_id, rok)
        DO UPDATE SET stawka = excluded.stawka, podstawa = excluded.podstawa
        """,
        (srodek_trwaly_id, rok, str(stawka), podstawa),
    )
    core_dziennik.zapisz(
        conn,
        operacja="zmiana_stawki_amortyzacji_na_rok",
        encja="srodek_trwaly",
        encja_id=srodek_trwaly_id,
        dane_przed={
            "rok": rok,
            "stawka": None if przed is None else przed[0],
            "podstawa": None if przed is None else przed[1],
        },
        dane_po={"rok": rok, "stawka": str(stawka), "podstawa": podstawa},
    )
