"""Reguła odpisu na ZFŚS za rok: progi etatów, sposób tworzenia funduszu, odpis i jego pierwsza część."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place.dane_zfss import DaneZfss, TworzenieZfss
from eliczydlo.moduly.place.podstawy import (
    ZFSS_3_1,
    ZFSS_3_1C,
    ZFSS_3_3,
    ZFSS_4_1,
    ZFSS_4_2,
    ZFSS_5_2,
    ZFSS_5_3,
    ZFSS_5_4,
    ZFSS_5_7,
    ZFSS_6_2,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Ustawa o ZFŚS w tekście DU/2024/288 ma wartości od 1 stycznia 2026, tak jak pozostałe wybory płac.
OD = date(2026, 1, 1)
OKNO = Okno(OD, None)


def odpis_zfss(r: Rachunek, d: DaneZfss) -> Obliczenie:
    # Porównuje się pełną liczbę etatów, bo 50,01 i 50 to różne stany. Obcięcie do części całkowitej ukryłoby to.
    etaty = r.dana("etaty", "Etaty na 1 stycznia", d.etaty_1_stycznia, Jednostka.ETATY)
    prog_50 = r.przepis("place.zfss_prog_etatow", jako="prog_50")
    prog_20 = r.przepis("place.zfss_prog_zwiazek", jako="prog_20")
    ma_prog_50 = r.porownaj(
        "ma_prog_50", "Etaty co najmniej próg 50", etaty, Relacja.NIE_MNIEJSZE, prog_50, (ZFSS_3_1,)
    )
    ma_prog_20 = r.porownaj(
        "ma_prog_20", "Etaty co najmniej próg 20", etaty, Relacja.NIE_MNIEJSZE, prog_20, (ZFSS_3_1C,)
    )
    # Wniosek związku przy mniej niż 20 etatach nie daje żadnego funduszu, więc to odmowa, a nie zero.
    if d.sposob is TworzenieZfss.WNIOSEK_ZWIAZKU and not ma_prog_20:
        raise Odmowa(
            kod="place.zfss_sposob",
            komunikat=(
                "Wniosek związku tworzy fundusz od 20 etatów, a na 1 stycznia było "
                f"{wartosc_tekst(d.etaty_1_stycznia, Jednostka.ETATY)}."
            ),
            co_dalej="Wybierz fundusz dobrowolny albo brak funduszu.",
            pole="sposob",
        )
    tworzony, opis, przepisy = _fundusz(d, ma_prog_50, ma_prog_20)
    r.ustal("fundusz", "Fundusz trzeba utworzyć albo jest prowadzony", tworzony, opis, przepisy)
    if not tworzony:
        return r.wynik(r.zero("odpis", "Odpis na fundusz socjalny", "Fundusz nie powstaje.", przepisy))
    przecietne = r.wieksza(
        "przecietne",
        "Przeciętne wynagrodzenie miesięczne dla ZFŚS",
        r.przepis("place.zfss_przecietne_rok", jako="przecietne_rok"),
        r.przepis("place.zfss_przecietne_ii_polrocze", jako="przecietne_polrocze"),
        przepisy=(ZFSS_5_2, ZFSS_5_7),
    )
    procent_zwykly = r.przepis("place.zfss_procent_odpisu", jako="procent_zwykly")
    procent_szczegolny = r.przepis("place.zfss_odpis_szczegolny", jako="procent_szczegolny")
    procent_niepelnosprawni = r.przepis("place.zfss_zwiekszenie_niepelnosprawni", jako="procent_niepelnosprawni")
    procent_pierwsza = r.przepis("place.zfss_procent_pierwszej_raty", jako="procent_pierwsza")
    # Liczby etatów są ETATY, bo przeciętna liczba zatrudnionych w przeliczeniu na etaty bywa ułamkiem.
    zwykla = r.dana(
        "przecietna_zwykla", "Przeciętna liczba etatów, odpis podstawowy", d.przecietna_zwykla, Jednostka.ETATY,
    )
    szczegolna = r.dana(
        "przecietna_szczegolna", "Przeciętna liczba etatów, odpis szczególny", d.przecietna_szczegolna,
        Jednostka.ETATY,
    )
    niepelnosprawni = r.dana(
        "niepelnosprawni", "Etaty zatrudnionych ze znacznym lub umiarkowanym stopniem niepełnosprawności",
        d.niepelnosprawni_do_zwiekszenia, Jednostka.ETATY,
    )
    odpis_zwykly = r.iloczyn(
        "odpis_zwykly", "Odpis podstawowy, art. 5 ust. 2", przecietne, procent_zwykly, zwykla, przepisy=(ZFSS_5_2,)
    )
    odpis_szczegolny = r.iloczyn(
        "odpis_szczegolny", "Odpis podstawowy szczególny, art. 5 ust. 3", przecietne, procent_szczegolny, szczegolna,
        przepisy=(ZFSS_5_3,),
    )
    podstawowy = r.suma(
        "podstawowy", "Odpis podstawowy, art. 5 ust. 1 do 3", odpis_zwykly, odpis_szczegolny,
        przepisy=(ZFSS_5_2, ZFSS_5_3),
    )
    zwiekszenie = r.iloczyn(
        "zwiekszenie", "Zwiększenie dla niepełnosprawnych, art. 5 ust. 4", przecietne, procent_niepelnosprawni,
        niepelnosprawni, przepisy=(ZFSS_5_4,),
    )
    odpis_surowy = r.suma(
        "odpis_surowy", "Odpis przed zaokrągleniem", podstawowy, zwiekszenie, przepisy=(ZFSS_5_2, ZFSS_5_4),
    )
    odpis = r.zaokraglij("odpis", "Odpis na fundusz socjalny", odpis_surowy, Zaokraglenie.GROSZ_OD_POLOWY, (ZFSS_5_2,))
    # Pierwsza część liczy się z podstawowego przed zaokrągleniem, bo ustawa mówi o co najmniej 75 %.
    pierwsza_surowa = r.iloczyn(
        "pierwsza_surowa", "Pierwsza część przed zaokrągleniem", podstawowy, procent_pierwsza, przepisy=(ZFSS_6_2,),
    )
    pierwsza = r.zaokraglij(
        "pierwsza_czesc", "Pierwsza część odpisu, do 31 maja", pierwsza_surowa, Zaokraglenie.GROSZ_W_GORE,
        (ZFSS_6_2,),
    )
    r.termin("place.termin_zfss_pierwsza", r.dzien)
    r.termin("place.termin_zfss_calosc", r.dzien)
    return r.wynik(odpis, pierwsza)


def _fundusz(d: DaneZfss, ma_prog_50: bool, ma_prog_20: bool) -> tuple[bool, str, tuple[Podstawa, ...]]:
    # Wyłączenie układem albo regulaminem wygrywa z progiem, bo art. 4 ust. 1 i 2 pozwala go ustalić dowolnie.
    match d.sposob:
        case TworzenieZfss.WYLACZONE_UKLADEM_LUB_REGULAMINEM:
            return False, "Układ zbiorowy albo regulamin wyłącza fundusz.", (ZFSS_4_1, ZFSS_4_2)
        case _ if ma_prog_50:
            return True, "Pracodawca zatrudnia co najmniej 50 etatów na 1 stycznia.", (ZFSS_3_1,)
        case TworzenieZfss.WNIOSEK_ZWIAZKU if ma_prog_20:
            return True, "Na wniosek związku zakładowego fundusz tworzy pracodawca od 20 etatów.", (ZFSS_3_1C,)
        case TworzenieZfss.DOBROWOLNE:
            return True, "Fundusz tworzy pracodawca na swój wniosek.", (ZFSS_3_3,)
        case _:
            return False, "Fundusz nie jest obowiązkowy i nie został wybrany.", (ZFSS_3_1, ZFSS_3_3)


WYBOR_ZFSS: Wybor[DaneZfss] = Wybor(
    klucz="place.zfss",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=odpis_zfss, okno=OKNO),),
)
