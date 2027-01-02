"""Reguły ZUS-IWA: obowiązek informacji o wypadkowej składce płatnika, przy średniej co najmniej 10 ubezpieczonych."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.zus.dane_krus_iwa import DaneIwa
from eliczydlo.moduly.zus.podstawy import IWA_5_4, WYP_28_2, WYP_28_3, WYP_31_7
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Obowiązek czyta się z ustawy o składkach wypadkowych od stanu prawnego DU/2025/1644 z 6.11.2025. Wcześniej program nie zna terminów ZUS-IWA.
OD_IWA = date(2025, 11, 6)

KOD_IWA_BEZ_ZGLOSZEN = "zus.iwa_bez_zgloszen"
KOD_IWA_ROK_TRWA = "zus.iwa_rok_trwa"
KOD_IWA_BEZ_PYTANIA = "zus.iwa_bez_pytania"

_PODSTAWY_SREDNIEJ: tuple[Podstawa, ...] = (WYP_28_3,)
_PODSTAWY_PROGU: tuple[Podstawa, ...] = (WYP_28_2,)
_PODSTAWY_OBOWIAZKU: tuple[Podstawa, ...] = (WYP_31_7,)


def obowiazek_iwa(r: Rachunek, d: DaneIwa) -> Obliczenie:
    if not d.podlegajacy:
        raise Odmowa(
            KOD_IWA_BEZ_ZGLOSZEN,
            "W tym roku nikt nie był zgłoszony do ubezpieczenia wypadkowego.",
            "Wybierz inny rok.",
            pole="rok",
            przepisy=_PODSTAWY_SREDNIEJ,
        )
    koniec = date(d.rok, 12, 31)
    suma = r.dana("suma", "Suma ubezpieczonych z miesięcy zgłoszenia", Decimal(sum(d.podlegajacy)), Jednostka.SZTUKI)
    miesiace = r.dana("miesiace", "Liczba miesięcy zgłoszenia", Decimal(len(d.podlegajacy)), Jednostka.MIESIACE)
    srednia = r.iloraz("srednia", "Średnia liczba ubezpieczonych", suma, miesiace, _PODSTAWY_SREDNIEJ)
    liczba = r.zaokraglij(
        "liczba", "Liczba ubezpieczonych do ZUS-IWA", srednia, Zaokraglenie.JEDNOSC_OD_POLOWY, (IWA_5_4,)
    )
    prog = r.przepis("zus.iwa_liczba_ubezpieczonych", koniec)
    ma_prog = r.porownaj(
        "liczba_od_progu", "Liczba ubezpieczonych nie mniejsza niż próg", liczba, Relacja.NIE_MNIEJSZE, prog,
        _PODSTAWY_PROGU,
    )

    nie_odpowiedz = d.zgloszony_caly_rok is False or d.zgloszony_w_styczniu is False
    brak_odpowiedzi = d.zgloszony_caly_rok is None or d.zgloszony_w_styczniu is None
    obowiazek = ma_prog and not nie_odpowiedz
    do_potwierdzenia = obowiazek and brak_odpowiedzi

    r.ustal(
        "obowiazek", "Obowiązek złożenia ZUS-IWA", obowiazek,
        "Przy średniej co najmniej 10 obowiązek jest, gdy firma była zgłoszona cały rok i w styczniu.",
        _PODSTAWY_OBOWIAZKU,
    )
    r.ustal(
        "do_potwierdzenia", "Odpowiedzi firmy trzeba potwierdzić", do_potwierdzenia,
        "Brak odpowiedzi na pytanie o cały rok albo o styczeń.", _PODSTAWY_OBOWIAZKU,
    )
    if obowiazek:
        r.termin("zus.termin_iwa", koniec)
        r.termin("zus.termin_zawiadomienia_stopy", koniec, jako="zawiadomienie_do")
    return r.wynik()


WYBOR_IWA: Wybor[DaneIwa] = Wybor(
    klucz="zus.obowiazek_iwa",
    od=OD_IWA,
    wiersze=(Wiersz(gdy=Gdy(), regula=obowiazek_iwa, okno=Okno(OD_IWA, None)),),
)
