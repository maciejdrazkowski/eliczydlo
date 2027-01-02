"""Reguły interpretacji indywidualnej: opłata, termin wydania z milczeniem organu i okres ochrony. Bez zapisu i bez SQL."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_interpretacja import DaneMilczacej, DaneOchrony, DaneOplaty, Rozliczenie
from eliczydlo.moduly.ordynacja.podstawy_interpretacja import (
    OP_139_4,
    OP_14D_1,
    OP_14F_2,
    OP_14M_2,
    OP_14O_1,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po, dzien_przed
from eliczydlo.silnik.podstawa import Jednostka
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_stanow",)

# Opłata i termin wydania obowiązują od nowelizacji z 21.04.2026, a okres ochrony od 7.11.2023.
_OD_NOWELI = date(2026, 4, 21)
_OD_OCHRONY = date(2023, 11, 7)


def sprawdz_stany(stany_faktyczne: int) -> None:
    # Wniosek bez stanu faktycznego nie ma czego opłacać ani rozpatrywać, więc odmowa jest ta sama przy zapisie.
    if stany_faktyczne < 1:
        raise Odmowa(
            "ordynacja.brak_stanow",
            "Wniosek ma co najmniej jeden stan faktyczny.",
            "Wpisz liczbę z wniosku.",
            pole="stany_faktyczne",
            przepisy=(OP_14F_2,),
        )


def oplata(r: Rachunek, d: DaneOplaty) -> Obliczenie:
    sprawdz_stany(d.stany_faktyczne)
    stawka = r.przepis("ordynacja.interpretacja_oplata", d.zlozono)
    # Opłatę pobiera się od każdego odrębnego stanu faktycznego, więc mnożymy przez liczbę stanów.
    stany = r.dana("stany_faktyczne", "Odrębne stany faktyczne", Decimal(d.stany_faktyczne), Jednostka.SZTUKI)
    razem = r.iloczyn("oplata_razem", "Opłata za wniosek", stawka, stany, przepisy=(OP_14F_2,))
    # Termin opłaty zapisuje się w ustaleniach, a usługa odczyta go stamtąd.
    r.termin("ordynacja.interpretacja_oplata_termin", d.zlozono)
    return r.wynik(razem)


def milczaca(r: Rachunek, d: DaneMilczacej) -> Obliczenie:
    miesiace = r.przepis("ordynacja.interpretacja_miesiace", d.otrzymano)
    po_miesiacach = r.przesun("termin_miesiace", "Termin po trzech miesiącach", d.otrzymano, miesiace, (OP_14D_1,))
    dni = r.dana("dni_wylaczone", "Dni wyłączone z terminu", Decimal(d.dni_wylaczone), Jednostka.DNI)
    po_dniach = r.przesun("termin_dni", "Termin po dniach wyłączonych", po_miesiacach, dni, (OP_139_4,))
    # Gdy termin przypada na dzień wolny, organ ma czas do następnego dnia roboczego, tak jak w piśmie.
    termin = r.termin("ordynacja.dzien_nastepny_roboczy", dzien_przed(po_dniach))
    wydac_do = termin.dzien
    r.ustal("wydac_do", "Ostatni dzień wydania interpretacji", wydac_do, "Dzień roboczy po końcu terminu.", (OP_14D_1,))
    # Wydanie w terminie przerywa milczenie. Późniejsze albo nieznane wydanie zostawia milczenie od dnia po terminie.
    jest_milczaca = d.wydano is None or d.wydano > wydac_do
    if jest_milczaca:
        r.ustal(
            "milczaca",
            "Interpretacja milcząca",
            True,
            "Organ nie wydał interpretacji w terminie, więc stanowisko uznaje się za prawidłowe.",
            (OP_14O_1,),
        )
        r.ustal(
            "milczaca_od",
            "Dzień interpretacji milczącej",
            dzien_po(wydac_do),
            "Dzień po upływie terminu wydania.",
            (OP_14O_1,),
        )
    else:
        r.ustal("milczaca", "Interpretacja milcząca", False, "Interpretację wydano w terminie.", (OP_14O_1,))
    return r.wynik()


def ochrona(r: Rachunek, d: DaneOchrony) -> Obliczenie:
    match d.rozliczenie:
        case Rozliczenie.ROCZNE:
            # Koniec roku podatkowego liczy usługa, bo spółka z o.o. ma rok z zeznania, a inne formy rok kalendarzowy.
            r.ustal(
                "chroni_do",
                "Koniec ochrony",
                d.koniec_roku_podatkowego,
                "Koniec roku podatkowego, w którym doręczono zmienioną interpretację.",
                (OP_14M_2,),
            )
        case Rozliczenie.KWARTALNE:
            # Ochrona obejmuje kwartał doręczenia i kwartał następny, więc przesuwamy o miesiące do końca następnego kwartału.
            miesiac = d.doreczono_zmiane.month
            koniec_kwartalu = ((miesiac - 1) // 3 + 1) * 3
            ile = r.dana(
                "miesiace_do_konca_kwartalu",
                "Miesiące do końca następnego kwartału",
                Decimal(koniec_kwartalu - miesiac + 3),
                Jednostka.MIESIACE,
            )
            za_kwartal = r.przesun(
                "koniec_kwartalu_nastepnego", "Dzień w następnym kwartale", d.doreczono_zmiane, ile, (OP_14M_2,)
            )
            r.koniec_miesiaca("chroni_do", "Koniec ochrony", za_kwartal, (OP_14M_2,))
        case Rozliczenie.MIESIECZNE:
            # Ochrona obejmuje miesiąc doręczenia i miesiąc następny.
            ile = r.dana("miesiace_ochrony", "Miesiące do końca następnego miesiąca", Decimal(1), Jednostka.MIESIACE)
            za_miesiac = r.przesun("koniec_miesiaca_nastepnego", "Dzień w następnym miesiącu", d.doreczono_zmiane, ile, (OP_14M_2,))
            r.koniec_miesiaca("chroni_do", "Koniec ochrony", za_miesiac, (OP_14M_2,))
        case _:
            assert_never(d.rozliczenie)
    return r.wynik()


OPLATA: Wybor[DaneOplaty] = Wybor(
    "ordynacja.interpretacja_oplata",
    _OD_NOWELI,
    (Wiersz(Gdy(), oplata, Okno(_OD_NOWELI, None)),),
)

MILCZACA: Wybor[DaneMilczacej] = Wybor(
    "ordynacja.interpretacja_milczaca",
    _OD_NOWELI,
    (Wiersz(Gdy(), milczaca, Okno(_OD_NOWELI, None)),),
)

OCHRONA: Wybor[DaneOchrony] = Wybor(
    "ordynacja.interpretacja_ochrona",
    _OD_OCHRONY,
    (Wiersz(Gdy(), ochrona, Okno(_OD_OCHRONY, None)),),
)

WYBORY_INTERPRETACJA = (OPLATA, MILCZACA, OCHRONA)
