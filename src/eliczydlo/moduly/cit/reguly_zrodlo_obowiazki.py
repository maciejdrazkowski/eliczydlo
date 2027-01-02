"""Reguły obowiązków podatku u źródła: oświadczenie, zawiadomienie, IFT-2R, CIT-10Z, opinia i zwrot.

Terminy liczy się od dnia, który wyznacza przepis: przekroczenie progu, koniec roku, dzień wypłaty albo dzień wniosku.
Program nie wysyła IFT-2R ani CIT-10Z, więc reguła tylko mówi, czy obowiązek jest i do kiedy.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_zrodlo_obowiazki import (
    DaneObowiazkowZrodla,
    DaneOpinii,
    DaneZwrotu,
    ObowiazekZrodla,
    Wnioskodawca,
)
from eliczydlo.moduly.cit.podstawy import (
    CIT_26_1,
    CIT_26_2E,
    CIT_26_3A,
    CIT_26_3B,
    CIT_26_3F,
    CIT_26_7A,
    CIT_26_7C,
    CIT_26_7G,
    CIT_26A_1,
    CIT_28B_1,
    CIT_28B_2_2,
    OD_ROKU_PODATKOWEGO,
    ORD_63_1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Kody odmów tej części: oświadczenie i zwrot. Usługa zgłasza odmowy złożenia tymi samymi kodami.
KODY_ODMOW: tuple[str, ...] = (
    "cit.zrodlo_oswiadczenie_pelnomocnik",
    "cit.zrodlo_oswiadczenie_skladajacy",
    "cit.zrodlo_zlozenie_obce",
    "cit.zwrot_platnik_bez_ciezaru",
    "cit.zwrot_brak_poboru",
)

# Klucze terminów z tabeli przepisów. Usługa czyta z nich termin obowiązku, więc nazwy są wspólne.
KLUCZE_TERMINOW: dict[ObowiazekZrodla, str] = {
    ObowiazekZrodla.OSWIADCZENIE: "cit.zrodlo_oswiadczenie",
    ObowiazekZrodla.OSWIADCZENIE_DALSZE: "cit.zrodlo_oswiadczenie_dalsze",
    ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD: "cit.zrodlo_zawiadomienie_zaklad",
    ObowiazekZrodla.IFT2R: "cit.ift2r_roczna",
    ObowiazekZrodla.IFT2R_WNIOSEK: "cit.ift2r_wniosek",
    ObowiazekZrodla.CIT10Z: "cit.cit10z_termin",
}
KLUCZ_TERMINU_OPINII = "cit.opinia_termin"
KLUCZ_TERMINU_OPLATY_OPINII = "cit.opinia_oplata_termin"
KLUCZ_TERMINU_ZWROTU = "cit.zrodlo_zwrot_termin"
KLUCZ_OPLATY_OPINII = "cit.opinia_oplata"

_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=przepisy)


def obowiazki_zrodla(r: Rachunek, d: DaneObowiazkowZrodla) -> Obliczenie:
    """Obowiązki roku z terminami. Obowiązek bez wypadającego terminu nie dostaje terminu w wyniku."""
    r.ustal(
        "poza_zakresem",
        "Przypadki poza obsługą",
        "CIT-6R, art. 22 ust. 4b, 25a, 26 ust. 1b i 4",
        "Tych przypadków program nie obsługuje, rozlicza je się ręcznie.",
        (CIT_26_1,),
    )
    if d.dzien_przekroczenia is not None:
        r.ustal(
            "oswiadczenie",
            "Próg 2 000 000 zł przekroczony",
            True,
            "Suma wypłat podmiotowi powiązanemu spoza Polski przekroczyła próg, więc płatnik składa oświadczenie.",
            (CIT_26_2E, CIT_26_7C),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.OSWIADCZENIE], d.dzien_przekroczenia)
    if d.oswiadczenie_zlozono is not None and d.dalsze_wyplaty:
        r.ustal(
            "oswiadczenie_dalsze",
            "Dalsze wypłaty po oświadczeniu",
            True,
            "Po złożeniu oświadczenia były dalsze wypłaty, więc płatnik składa kolejne oświadczenie do końca roku.",
            (CIT_26_7G,),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.OSWIADCZENIE_DALSZE], d.koniec_roku)
    if d.dzien_wyplaty_zakladowi is not None:
        r.ustal(
            "zawiadomienie_zaklad",
            "Wypłata zakładowi bez poboru",
            True,
            "Wypłata zakładowi zagranicznemu była bez poboru podatku, więc trzeba ją zawiadomić.",
            (CIT_26_3F,),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD], d.dzien_wyplaty_zakladowi)
    if d.byl_nierezydent:
        r.ustal(
            "ift2r",
            "Wypłaty nierezydentowi",
            True,
            "Były wypłaty na rzecz nierezydenta, więc jest roczna informacja IFT-2R.",
            (CIT_26_3A,),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.IFT2R], d.koniec_roku)
    if d.dzien_wniosku_informacji is not None:
        r.ustal(
            "ift2r_wniosek",
            "Wniosek o informację IFT-2R",
            True,
            "Nierezydent złożył wniosek o informację, którą płatnik wysyła w 14 dni.",
            (CIT_26_3B,),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.IFT2R_WNIOSEK], d.dzien_wniosku_informacji)
    if d.byly_wyplaty and d.pobrano_podatek:
        r.ustal(
            "cit10z",
            "Roczna deklaracja CIT-10Z",
            True,
            "Były wypłaty z art. 21 i 22, od których pobrano podatek, więc jest roczna deklaracja.",
            (CIT_26A_1,),
        )
        r.termin(KLUCZE_TERMINOW[ObowiazekZrodla.CIT10Z], d.koniec_roku)
    return r.wynik()


def opinia_preferencji(r: Rachunek, d: DaneOpinii) -> Obliczenie:
    """Opłata za wniosek i dwa terminy: opłata w 7 dni od wniosku, opinia w 6 miesięcy od wniosku."""
    oplata = r.przepis(KLUCZ_OPLATY_OPINII, jako="oplata")
    r.termin(KLUCZ_TERMINU_OPLATY_OPINII, d.dzien_wniosku)
    r.termin(KLUCZ_TERMINU_OPINII, d.dzien_wniosku)
    return r.wynik(oplata)


def zwrot_zrodla(r: Rachunek, d: DaneZwrotu) -> Obliczenie:
    """Zwrot to pobrany podatek ponad należny według umowy, najwyżej tyle, ile pobrano."""
    if d.wnioskodawca is Wnioskodawca.PLATNIK and not d.wlasne_srodki:
        raise _odmowa(
            "cit.zwrot_platnik_bez_ciezaru",
            "Płatnik dostaje zwrot tylko wtedy, gdy zapłacił podatek z własnych środków.",
            "Wniosek składa podatnik.",
            "wlasne_srodki",
            (CIT_28B_2_2,),
        )
    if d.pobrany <= Decimal(0):
        raise _odmowa(
            "cit.zwrot_brak_poboru",
            "Nie pobrano podatku, więc nie ma czego zwracać.",
            "Sprawdź kwotę pobranego podatku.",
            "pobrany",
            (CIT_28B_1,),
        )
    pobrany = r.dana("pobrany", "Pobrany podatek", d.pobrany, Jednostka.ZL)
    podstawa = r.dana("podstawa", "Podstawa podatku", d.podstawa, Jednostka.ZL)
    stawka = r.dana("stawka_nalezna", "Stawka według umowy", d.stawka_nalezna, Jednostka.ULAMEK)
    surowy = r.iloczyn("nalezny_surowy", "Podatek należny przed zaokrągleniem", podstawa, stawka, przepisy=(CIT_28B_1,))
    nalezny = r.zaokraglij("nalezny", "Podatek należny", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (ORD_63_1,))
    roznica = r.roznica("zwrot_surowy", "Pobrany minus należny", pobrany, nalezny, przepisy=(CIT_28B_1,))
    zero = r.zero("zero_zwrotu", "Zero", "Pobrano nie więcej niż należy.", (CIT_28B_1,))
    zwrot = r.wieksza("zwrot", "Zwrot podatku", zero, roznica, przepisy=(CIT_28B_1,))
    r.termin(KLUCZ_TERMINU_ZWROTU, d.dzien_wniosku)
    return r.wynik(nalezny, zwrot)


WYBOR_OBOWIAZKI_ZRODLA: Wybor[DaneObowiazkowZrodla] = Wybor(
    klucz="cit.obowiazki_zrodla",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(Wiersz(gdy=Gdy(), regula=obowiazki_zrodla, okno=_OKNO_OD_ROKU),),
)

WYBOR_OPINIA_PREFERENCJI: Wybor[DaneOpinii] = Wybor(
    klucz="cit.opinia_preferencji",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(Wiersz(gdy=Gdy(), regula=opinia_preferencji, okno=_OKNO_OD_ROKU),),
)

WYBOR_ZWROT_ZRODLA: Wybor[DaneZwrotu] = Wybor(
    klucz="cit.zwrot_zrodla",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(Wiersz(gdy=Gdy(), regula=zwrot_zrodla, okno=_OKNO_OD_ROKU),),
)

WYBORY_ZRODLA_OBOWIAZKI: tuple[Wybor[DaneObowiazkowZrodla] | Wybor[DaneOpinii] | Wybor[DaneZwrotu], ...] = (
    WYBOR_OBOWIAZKI_ZRODLA,
    WYBOR_OPINIA_PREFERENCJI,
    WYBOR_ZWROT_ZRODLA,
)
