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
    OP_12_1,
    OP_193A_1,
    OP_193A_1A,
    OP_193A_1A_1,
    OP_274_2,
    OP_46,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_doreczenia_korekty",)

# Przepisy o pismach automatycznych w e-US obowiązują od 1.01.2027, bo art. 35ca mówi o podatnikach.
_OD_AUTOMATU = date(2027, 1, 1)
# Żądanie JPK liczy się od najstarszego tekstu w akty.toml (stan 17.12.2024). Wyłączenie faktur ustrukturyzowanych
# w przepisie o wyłączeniu ma punkty od 1.02.2026, a wcześniej przepis nie ma ich wcale. Data stanu 21.04.2026 nie jest początkiem przepisu.
_OD_JPK = date(2024, 12, 17)
_OD_PUNKTU_1_JPK = date(2026, 2, 1)


def pismo_automatyczne(r: Rachunek, d: DanePismaAutomatycznego) -> Obliczenie:
    # Okres pism automatycznych zaczyna się 1.01.2027 (art. 46 DU/2026/1098). Odczyt zostaje w śladzie.
    r.obowiazuje("ordynacja.pisma_automatyczne", jako="pisma")
    if d.zlozono_inaczej:
        # Pismo złożone inaczej nie jest zaakceptowane, bez względu na dane (art. 35ca ust. 6).
        r.ustal(
            "zaakceptowane", "Pismo zaakceptowane", False,
            "Pismo złożono inaczej.", (KAS_35CA_6, OP_46),
        )
        return r.wynik()
    if d.zatwierdzono is not None:
        zlozone, przepis = d.zatwierdzono, KAS_35CA_5
    elif d.pelne_dane:
        # Bez zatwierdzenia pismo z pełnymi danymi składa się automatycznie w dniu upływu terminu (art. 35ca ust. 4).
        zlozone = _termin_przesuniety(r, d.termin_zlozenia, "termin_zlozenia")
        przepis = KAS_35CA_4
    else:
        r.ustal(
            "zaakceptowane", "Pismo zaakceptowane", False,
            "Brakuje danych do automatycznej akceptacji.", (KAS_35CA_4, OP_46),
        )
        r.ustal("uwaga", "Uwaga", "Złóż to pismo samodzielnie.", "Pismo bez pełnych danych.", (KAS_35CA_4,))
        return r.wynik()
    r.ustal("zlozone_dnia", "Dzień złożenia pisma", zlozone, "Dzień złożenia według przepisu.", (przepis,))
    if d.odrzucono:
        # Samo odrzucenie bez złożenia pisma inaczej nie wstrzymuje akceptacji (art. 35ca ust. 6).
        r.ustal(
            "uwaga", "Uwaga", "Odrzucenie bez złożenia pisma w inny sposób nie wstrzymuje akceptacji.",
            "Pismo odrzucono, ale nie złożono go inaczej.", (KAS_35CA_6,),
        )
    r.ustal(
        "zaakceptowane", "Pismo zaakceptowane", True,
        "Pismo złożono automatycznie albo po zatwierdzeniu.", (przepis, OP_46),
    )
    return r.wynik()


def _termin_przesuniety(r: Rachunek, termin: date, jako: str) -> date:
    # Termin przypadający na sobotę albo dzień wolny przechodzi na następny dzień roboczy (art. 12 Ordynacji).
    # Tabela liczy dzień po dniu przed terminem, więc termin roboczy wychodzi bez zmiany.
    return r.termin("ordynacja.dzien_nastepny_roboczy", dzien_przed(termin), jako=jako, wersja_na=r.dzien).dzien


def wplata_po_akceptacji(r: Rachunek, d: DaneWplatyPoAkceptacji) -> Obliczenie:
    platnosc = _termin_przesuniety(r, d.termin_platnosci, "termin_platnosci")
    r.termin("ordynacja.informacja_o_wplacie", platnosc, jako="informacja_do")
    zaplac_do: date | None = None
    if d.doreczono_informacje is not None:
        zaplac_do = r.termin("ordynacja.wplata_po_informacji", d.doreczono_informacje, jako="zaplac_do").dzien
    zaplacono = d.zaplacono
    # Zapłata do końca terminu z informacji, a gdy informacji nie ma, także przed nią,
    # nie rodzi odsetek za zwłokę (art. 35cc ust. 3), ale tylko przy piśmie zaakceptowanym automatycznie (ust. 1).
    bez = (
        d.zaakceptowane_automatycznie
        and zaplacono is not None
        and (zaplac_do is None or zaplacono <= zaplac_do)
    )
    r.ustal(
        "bez_odsetek", "Wpłata bez odsetek", bez,
        "Pismo zaakceptowane automatycznie, a zapłata w terminie z informacji albo przed nią.", (KAS_35CC_3,),
    )
    # Okres zaczyna się dnia po terminie płatności, więc zapłata w tym dniu albo wcześniej okresu nie ma.
    if bez and zaplacono is not None and zaplacono > platnosc:
        r.ustal(
            "bez_odsetek_od", "Pierwszy dzień bez odsetek", dzien_po(platnosc),
            "Dzień po terminie płatności.", (KAS_35CC_3, OP_12_1),
        )
        r.ustal("bez_odsetek_do", "Ostatni dzień bez odsetek", zaplacono, "Dzień zapłaty.", (KAS_35CC_3,))
    return r.wynik()


def korekta_organu(r: Rachunek, d: DaneKorektyOrganu) -> Obliczenie:
    od = dzien_po(_termin_przesuniety(r, d.termin_platnosci, "termin_platnosci"))
    do: date | None
    przepisy: tuple[Podstawa, ...]
    # Własna korekta zwalnia z odsetek tylko wtedy, gdy poprawia błąd urzędu (art. 35cb ust. 3 w zw. z ust. 1).
    wlasna = d.wlasna_korekta if d.korekta_poprawia_blad_organu else None
    if d.doreczono_korekte is None:
        # Bez informacji o korekcie liczy się tylko własna korekta złożona przed terminem (ust. 3).
        do, przepisy = wlasna, (KAS_35CB_3,)
    else:
        sprzeciw = r.termin("ordynacja.sprzeciw_od_korekty", d.doreczono_korekte, jako="sprzeciw").dzien
        # Gdy są obie daty, liczy się własna korekta złożona przed doręczeniem korekty organu (ust. 3).
        przed_doreczeniem = wlasna is not None and r.porownaj_dni(
            "przed_doreczeniem", "Własna korekta przed doręczeniem korekty organu",
            wlasna, Relacja.MNIEJSZE, d.doreczono_korekte, (KAS_35CB_3,),
        )
        if przed_doreczeniem:
            # Własna korekta kończy okres zamiast końca sprzeciwu z ust. 2, więc oba przepisy są w śladzie.
            do, przepisy = wlasna, (KAS_35CB_3, KAS_35CB_2)
        else:
            do, przepisy = sprzeciw, (KAS_35CB_2,)
    if do is None:
        if d.doreczono_korekte is None and d.wlasna_korekta is None:
            raise Odmowa(
                "ordynacja.brak_doreczenia_korekty",
                "Podaj dzień doręczenia informacji o korekcie albo dzień własnej korekty.",
                "Dzień jest w poświadczeniu doręczenia.",
                pole="doreczono_korekte",
                przepisy=(OP_274_2,),
            )
        # Własna korekta bez błędu urzędu nie tworzy okresu bez odsetek, więc to nie jest odmowa, tylko brak okresu.
        r.ustal(
            "bez_odsetek", "Korekta organu bez odsetek", False,
            "Własna korekta nie poprawia błędu urzędu, więc nie zwalnia z odsetek.", (KAS_35CB_3,),
        )
        return r.wynik()
    bez = do >= od
    r.ustal(
        "bez_odsetek", "Korekta organu bez odsetek", bez,
        "Okres bez odsetek od dnia po terminie płatności do końca sprzeciwu albo własnej korekty.", przepisy,
    )
    if bez:
        r.ustal(
            "bez_odsetek_od", "Pierwszy dzień bez odsetek", od, "Dzień po terminie płatności.",
            (*przepisy, OP_12_1),
        )
        r.ustal("bez_odsetek_do", "Ostatni dzień bez odsetek", do, "Koniec sprzeciwu albo własnej korekty.", przepisy)
    return r.wynik()


def zadanie_jpk(r: Rachunek, d: DaneZadaniaJpk) -> Obliczenie:
    # Faktury ustrukturyzowane w KSeF są wyłączone z żądania (art. 193a), a pozostałe dokumenty tylko z programu.
    moze = d.prowadzone_programem and d.dokument is not DokumentZadany.FAKTURA_KSEF
    wylaczenie = OP_193A_1A_1 if r.dzien >= _OD_PUNKTU_1_JPK else OP_193A_1A
    r.ustal(
        "moze_zadac", "Organ może żądać dokumentu w JPK", moze,
        "Dokument prowadzony programem, który nie jest fakturą w KSeF.", (OP_193A_1, wylaczenie),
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
