"""Reguły pism automatycznych w e-US, wpłat i korekt bez odsetek oraz żądania JPK. Bez zapisu i bez SQL."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_e_us import (
    DaneKorektyOrganu,
    DanePismaAutomatycznego,
    DaneWplatyPoAkceptacji,
    DaneZadaniaJpk,
    DokumentZadany,
)
from eliczydlo.moduly.ordynacja.podstawy_e_us import (
    KAS_35CA_4,
    KAS_35CA_5,
    KAS_35CA_6,
    KAS_35CB_2,
    KAS_35CB_3,
    KAS_35CC_1,
    KAS_35CC_3,
    OP_193A_1A_1,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_doreczenia_korekty",)

# Przepisy o pismach automatycznych w e-US obowiązują od 1.01.2027, bo art. 35ca mówi o podatnikach.
_OD_AUTOMATU = date(2027, 1, 1)
# Żądanie JPK obowiązuje od nowelizacji z 21.04.2026.
_OD_JPK = date(2026, 4, 21)


def pismo_automatyczne(r: Rachunek, d: DanePismaAutomatycznego) -> Obliczenie:
    if d.odrzucono or d.zlozono_inaczej:
        # Odrzucone albo złożone inaczej pismo nie jest zaakceptowane, bez względu na dane.
        r.ustal(
            "zaakceptowane", "Pismo zaakceptowane", False,
            "Pismo odrzucono albo złożono inaczej.", (KAS_35CA_6,),
        )
        return r.wynik()
    if d.zatwierdzono is not None:
        zlozone, przepis = d.zatwierdzono, KAS_35CA_5
    elif d.pelne_dane:
        # Bez zatwierdzenia pismo z pełnymi danymi składa się automatycznie w dniu upływu terminu.
        zlozone, przepis = d.termin_zlozenia, KAS_35CA_4
    else:
        r.ustal(
            "zaakceptowane", "Pismo zaakceptowane", False,
            "Brakuje danych do automatycznej akceptacji.", (KAS_35CA_4,),
        )
        r.ustal("uwaga", "Uwaga", "Złóż to pismo samodzielnie.", "Pismo bez pełnych danych.", (KAS_35CA_4,))
        return r.wynik()
    r.ustal("zlozone_dnia", "Dzień złożenia pisma", zlozone, "Dzień złożenia według przepisu.", (przepis,))
    r.ustal("zaakceptowane", "Pismo zaakceptowane", True, "Pismo złożono automatycznie albo po zatwierdzeniu.", (przepis,))
    return r.wynik()


def wplata_po_akceptacji(r: Rachunek, d: DaneWplatyPoAkceptacji) -> Obliczenie:
    r.termin("ordynacja.informacja_o_wplacie", d.termin_platnosci, jako="informacja_do")
    zaplac_do: date | None = None
    if d.doreczono_informacje is not None:
        zaplac_do = r.termin("ordynacja.wplata_po_informacji", d.doreczono_informacje, jako="zaplac_do").dzien
    zaplacono = d.zaplacono
    # Wpłata po terminie płatności, a przed końcem terminu z informacji, albo przed samą informacją, nie ma odsetek.
    bez = zaplacono is not None and zaplacono > d.termin_platnosci and (zaplac_do is None or zaplacono <= zaplac_do)
    r.ustal(
        "bez_odsetek", "Wpłata bez odsetek", bez,
        "Zapłata po terminie płatności i w terminie z informacji albo przed nią.", (KAS_35CC_3,),
    )
    if zaplacono is not None and bez:
        r.ustal(
            "bez_odsetek_od", "Pierwszy dzień bez odsetek", dzien_po(d.termin_platnosci),
            "Dzień po terminie płatności.", (KAS_35CC_3,),
        )
        r.ustal("bez_odsetek_do", "Ostatni dzień bez odsetek", zaplacono, "Dzień zapłaty.", (KAS_35CC_3,))
    return r.wynik()


def korekta_organu(r: Rachunek, d: DaneKorektyOrganu) -> Obliczenie:
    od = dzien_po(d.termin_platnosci)
    do: date | None
    przepis: Podstawa
    if d.doreczono_korekte is None:
        # Bez informacji o korekcie liczy się tylko własna korekta złożona przed terminem (ust. 3).
        do, przepis = d.wlasna_korekta, KAS_35CB_3
    else:
        sprzeciw = r.termin("ordynacja.sprzeciw_od_korekty", d.doreczono_korekte, jako="sprzeciw").dzien
        # Gdy są obie daty, liczy się własna korekta złożona przed doręczeniem korekty organu.
        if d.wlasna_korekta is not None and d.wlasna_korekta < d.doreczono_korekte:
            do, przepis = d.wlasna_korekta, KAS_35CB_3
        else:
            do, przepis = sprzeciw, KAS_35CB_2
    if do is None:
        raise Odmowa(
            "ordynacja.brak_doreczenia_korekty",
            "Podaj dzień doręczenia informacji o korekcie albo dzień własnej korekty.",
            "Dzień jest w poświadczeniu doręczenia.",
            pole="doreczono_korekte",
            przepisy=(KAS_35CB_2,),
        )
    bez = do >= od
    r.ustal(
        "bez_odsetek", "Korekta organu bez odsetek", bez,
        "Okres bez odsetek od dnia po terminie płatności do końca sprzeciwu albo własnej korekty.", (przepis,),
    )
    if bez:
        r.ustal("bez_odsetek_od", "Pierwszy dzień bez odsetek", od, "Dzień po terminie płatności.", (KAS_35CB_2,))
        r.ustal("bez_odsetek_do", "Ostatni dzień bez odsetek", do, "Koniec sprzeciwu albo własnej korekty.", (przepis,))
    return r.wynik()


def zadanie_jpk(r: Rachunek, d: DaneZadaniaJpk) -> Obliczenie:
    # Faktury ustrukturyzowane w KSeF są wyłączone z żądania (art. 193a § 1a pkt 1), a pozostałe dokumenty tylko z programu.
    moze = d.prowadzone_programem and d.dokument is not DokumentZadany.FAKTURA_KSEF
    r.ustal(
        "moze_zadac", "Organ może żądać dokumentu w JPK", moze,
        "Dokument prowadzony programem, który nie jest fakturą w KSeF.", (OP_193A_1A_1,),
    )
    return r.wynik()


PISMO_AUTOMATYCZNE = Wybor(
    "ordynacja.pismo_automatyczne",
    _OD_AUTOMATU,
    (Wiersz(Gdy(), pismo_automatyczne, Okno(_OD_AUTOMATU, None)),),
)

WPLATA_PO_AKCEPTACJI = Wybor(
    "ordynacja.wplata_po_akceptacji",
    _OD_AUTOMATU,
    (Wiersz(Gdy(), wplata_po_akceptacji, Okno(_OD_AUTOMATU, None)),),
)

KOREKTA_ORGANU = Wybor(
    "ordynacja.korekta_organu",
    _OD_AUTOMATU,
    (Wiersz(Gdy(), korekta_organu, Okno(_OD_AUTOMATU, None)),),
)

ZADANIE_JPK = Wybor(
    "ordynacja.zadanie_jpk",
    _OD_JPK,
    (Wiersz(Gdy(), zadanie_jpk, Okno(_OD_JPK, None)),),
)

WYBORY_E_US = (PISMO_AUTOMATYCZNE, WPLATA_PO_AKCEPTACJI, KOREKTA_ORGANU, ZADANIE_JPK)
