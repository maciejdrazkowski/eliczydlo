"""Reguły informacji o grupie podmiotów (CbCR) i informacji o schemacie podatkowym (MDR): obowiązek i termin.

CbCR liczy się z ustawy o wymianie informacji podatkowych z innymi państwami, a terminy MDR z Ordynacji podatkowej.
Program zna brzmienie art. 86b i 86c Ordynacji od 21.04.2026, więc wybór MDR zaczyna się od tej daty.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_raportowanie import (
    DaneCbcr,
    DaneMdr,
    InformacjaPromotora,
    RolaMdr,
    WalutaSprawozdania,
    najwczesniejsze_zdarzenie,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    OD_ROKU_PODATKOWEGO,
    ORD_86B_2,
    ORD_86B_3,
    ORD_86C_1,
    ORD_86C_5,
    WIM_82_1_1B,
    WIM_82_1_1C,
    WIM_82_2_1,
    WIM_82_2_2,
    WIM_82_3,
    WIM_84,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KLUCZ_WYBORU_CBCR = "cit.informacja_o_grupie"
KLUCZ_WYBORU_MDR = "cit.schemat_podatkowy"
# Ustalenie z obowiązkiem czyta usługa i wynik, a termin jest pod kluczem terminu w wyniku.
KLUCZ_OBOWIAZKU = "obowiazek"
KLUCZ_TERMINU_CBCR = "termin_cbcr"
KLUCZ_TERMINU_MDR = "termin_mdr"
# Termin od zdarzenia zapisuje się zawsze, także gdy wygrywa termin po informacji, żeby było widać porównanie.
_KLUCZ_TERMINU_ZDARZENIA_MDR = "termin_mdr_od_zdarzenia"

_PROG_ZL = "cit.cbcr_prog_zl"
_PROG_EURO = "cit.cbcr_prog_euro"
_TERMIN_CBCR = "cit.cbcr_termin"
_TERMIN_ROLI: dict[RolaMdr, str] = {
    RolaMdr.PROMOTOR: "cit.mdr_promotor",
    RolaMdr.KORZYSTAJACY: "cit.mdr_korzystajacy",
}
_TERMIN_PO_INFORMACJI = "cit.mdr_po_informacji"

KOD_CBCR_DOMINUJACA_ZAGRANICZNA = "cit.cbcr_dominujaca_zagraniczna"
KOD_CBCR_BRAK_ODPOWIEDZI = "cit.cbcr_brak_odpowiedzi"
KOD_CBCR_BRAK_PRZYCHODOW = "cit.cbcr_brak_przychodow"
KOD_MDR_BRAK_ZDARZENIA = "cit.mdr_brak_zdarzenia"
KODY_ODMOW: tuple[str, ...] = (
    KOD_CBCR_DOMINUJACA_ZAGRANICZNA,
    KOD_CBCR_BRAK_ODPOWIEDZI,
    KOD_CBCR_BRAK_PRZYCHODOW,
    KOD_MDR_BRAK_ZDARZENIA,
)

# Od tego dnia program zna brzmienie art. 86b i 86c Ordynacji, DU/1997/926 w tekście DU/2026/622.
OD_SCHEMATU_MDR = date(2026, 4, 21)


def brak_zdarzenia() -> Odmowa:
    return Odmowa(
        kod=KOD_MDR_BRAK_ZDARZENIA,
        komunikat="Nie podano żadnego zdarzenia, od którego biegnie termin.",
        co_dalej="Podaj co najmniej jedną datę.",
        pole="udostepniono",
        przepisy=(ORD_86C_1,),
    )


def informacja_o_grupie(r: Rachunek, d: DaneCbcr) -> Obliczenie:
    if not d.jednostka_dominujaca_w_polsce:
        # Obowiązek polskiej jednostki przy zagranicznej dominującej ustala art. 84, więc program nie liczy go sam.
        raise Odmowa(
            kod=KOD_CBCR_DOMINUJACA_ZAGRANICZNA,
            komunikat="Program nie ustala obowiązku, gdy jednostka dominująca jest za granicą.",
            co_dalej="Sprawdź obowiązek z art. 84 ustawy o wymianie informacji podatkowych.",
            pole="jednostka_dominujaca_w_polsce",
            przepisy=(WIM_84,),
        )
    if d.jednostki_w_roznych_panstwach is None:
        raise Odmowa(
            kod=KOD_CBCR_BRAK_ODPOWIEDZI,
            komunikat="Nie wiadomo, czy grupa działa w różnych państwach.",
            co_dalej="Podaj, czy jednostki grupy są w różnych państwach.",
            pole="jednostki_w_roznych_panstwach",
            przepisy=(WIM_82_1_1B,),
        )
    if not d.jednostki_w_roznych_panstwach:
        r.ustal(
            KLUCZ_OBOWIAZKU,
            "Obowiązek informacji o grupie podmiotów",
            False,
            "Jednostki grupy nie działają w różnych państwach.",
            (WIM_82_1_1B,),
        )
        return r.wynik()

    if d.waluta is WalutaSprawozdania.ZLOTY:
        przychody, pole, jednostka, klucz_progu = d.przychody_zl, "przychody_zl", Jednostka.ZL, _PROG_ZL
    else:
        przychody, pole, jednostka, klucz_progu = d.przychody_euro, "przychody_euro", Jednostka.EUR, _PROG_EURO
    if przychody is None:
        raise Odmowa(
            kod=KOD_CBCR_BRAK_PRZYCHODOW,
            komunikat="Brakuje skonsolidowanych przychodów grupy.",
            co_dalej="Wpisz przychody z poprzedniego roku obrotowego.",
            pole=pole,
            przepisy=(WIM_82_2_1, WIM_82_2_2),
        )

    prog = r.przepis(klucz_progu, jako="prog")
    # Próg za rok krótszy albo dłuższy niż 12 miesięcy idzie w stosunku rozpoczętych miesięcy do dwunastu.
    # Przy pełnym roku mnożenie i dzielenie dają ten sam próg, więc jeden rachunek obsługuje oba przypadki.
    miesiace = r.dana(
        "miesiace", "Rozpoczęte miesiące roku obrotowego", Decimal(d.rozpoczete_miesiace), Jednostka.MIESIACE
    )
    dwanascie = r.dana("miesiace_w_roku", "Miesiące w roku", Decimal(12), Jednostka.MIESIACE)
    prog_roku = r.proporcja("prog_roku", "Próg za rok obrotowy", prog, miesiace, dwanascie, (WIM_82_3,))
    kwota_przychodow = r.dana("przychody", "Skonsolidowane przychody grupy", przychody, jednostka)
    obowiazek = r.porownaj(
        "przychody_ponad_prog",
        "Przychody grupy przekroczyły próg",
        kwota_przychodow,
        Relacja.WIEKSZE,
        prog_roku,
        (WIM_82_1_1C,),
    )
    r.ustal(
        KLUCZ_OBOWIAZKU,
        "Obowiązek informacji o grupie podmiotów",
        obowiazek,
        "Obowiązek jest." if obowiazek else "Obowiązku nie ma.",
        (WIM_82_1_1C,),
    )
    if obowiazek:
        r.termin(_TERMIN_CBCR, d.koniec_roku_sprawozdawczego, jako=KLUCZ_TERMINU_CBCR)
    return r.wynik()


def schemat_podatkowy(r: Rachunek, d: DaneMdr) -> Obliczenie:
    zdarzenie = najwczesniejsze_zdarzenie(d)
    if zdarzenie is None:
        raise brak_zdarzenia()
    korzystajacy = d.rola is RolaMdr.KORZYSTAJACY
    if korzystajacy and d.informacja_promotora is InformacjaPromotora.NSP_ALBO_DOWOD_ZGLOSZENIA:
        r.ustal(
            KLUCZ_OBOWIAZKU,
            "Obowiązek informacji o schemacie podatkowym",
            False,
            "Promotor przekazał informację albo jest dowód zgłoszenia, więc korzystający nie składa informacji.",
            (ORD_86B_2, ORD_86B_3),
        )
        return r.wynik()

    r.ustal(
        KLUCZ_OBOWIAZKU,
        "Obowiązek informacji o schemacie podatkowym",
        True,
        "Obowiązek jest.",
        (ORD_86C_1,),
    )
    termin_od_zdarzenia = r.termin(_TERMIN_ROLI[d.rola], zdarzenie, jako=_KLUCZ_TERMINU_ZDARZENIA_MDR)
    dzien_informacji = d.dzien_informacji
    # Korzystający poinformowany o obowiązku po terminie od zdarzenia ma 14 dni od tej informacji, art. 86c § 5.
    if (
        korzystajacy
        and d.informacja_promotora is InformacjaPromotora.O_OBOWIAZKU
        and dzien_informacji is not None
        and r.porownaj_dni(
            "informacja_po_terminie",
            "Informacja o obowiązku przyszła po terminie od zdarzenia",
            dzien_informacji,
            Relacja.WIEKSZE,
            termin_od_zdarzenia.dzien,
            (ORD_86C_5,),
        )
    ):
        r.termin(_TERMIN_PO_INFORMACJI, dzien_informacji, jako=KLUCZ_TERMINU_MDR)
    else:
        r.termin(_TERMIN_ROLI[d.rola], zdarzenie, jako=KLUCZ_TERMINU_MDR)
    return r.wynik()


# Tabela CbCR zaczyna się 18.03.2026, bo wiersze BRAK_FORMA zaczynają się tego dnia. Wcześniejsza data zostawiłaby
# dziurę dla JDG i spółki cywilnej, a tabela z dziurą nie wczytuje się.
WYBOR_CBCR: Wybor[DaneCbcr] = Wybor(
    klucz=KLUCZ_WYBORU_CBCR,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=informacja_o_grupie,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_FORMA,
    ),
)

# Schemat dotyczy każdej formy, bo art. 86b i 86c mówią o promotorze i korzystającym bez ograniczenia formy.
WYBOR_SCHEMATU: Wybor[DaneMdr] = Wybor(
    klucz=KLUCZ_WYBORU_MDR,
    od=OD_SCHEMATU_MDR,
    wiersze=(
        Wiersz(
            gdy=Gdy(),
            regula=schemat_podatkowy,
            okno=Okno(OD_SCHEMATU_MDR, None),
        ),
    ),
)

WYBORY_RAPORTOWANIA: tuple[Wybor[DaneCbcr] | Wybor[DaneMdr], ...] = (WYBOR_CBCR, WYBOR_SCHEMATU)
