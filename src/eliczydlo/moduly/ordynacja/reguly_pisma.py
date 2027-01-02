"""Reguły pism organu: doręczenie z fikcją, odbiór, termin odpowiedzi i złożenie w e-US. Bez zapisu i bez SQL."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_pisma import (
    DaneDoreczeniaElektronicznego,
    DaneDoreczeniaPapierowego,
    DaneTerminuOdpowiedzi,
    DaneZlozeniaEus,
    JednostkaTerminu,
    Nadawca,
    SposobElektroniczny,
    SposobPapierowy,
    StanZgody,
)
from eliczydlo.moduly.ordynacja.podstawy import OP_12_5
from eliczydlo.moduly.ordynacja.podstawy_pisma import (
    DOR_41_1_PKT_3,
    DOR_42_2,
    KAS_35D_1,
    KAS_35D_4,
    KAS_35E_10_PKT_1,
    KAS_35E_10_PKT_2,
    KAS_35E_4_PKT_2,
    OP_148_1,
    OP_150_4,
    OP_153_2,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.e_us_brak_zgody",
    "ordynacja.e_us_przed_zgoda",
    "ordynacja.odebrano_przed_wplywem",
)

# Doręczenia elektroniczne obowiązują od tej daty, a papierowe i terminy odpowiedzi od nowelizacji z 21.04.2026.
_OD_EDOR = date(2024, 7, 17)
_OD_NOWELI = date(2026, 4, 21)

# Obowiązek doręczeń elektronicznych KAS i ZUS: art. 155 ust. 1 i 3 ustawy o doręczeniach elektronicznych, okres z rejestru.
# Inny organ nie ma okresu obowiązku, więc ustalenia nie dopisuje się.
_OBOWIAZEK_EDOR: dict[Nadawca, str] = {
    Nadawca.KAS: "ordynacja.e_doreczenia_kas",
    Nadawca.ZUS: "ordynacja.e_doreczenia_zus",
}


def _sprawdz_odbior(odebrano: date | None, wplyw: date, przepisy: tuple[Podstawa, ...] = ()) -> None:
    if odebrano is not None and odebrano < wplyw:
        raise Odmowa(
            "ordynacja.odebrano_przed_wplywem",
            "Dzień odbioru jest przed wpływem pisma.",
            "Popraw daty.",
            pole="odebrano",
            przepisy=przepisy,
        )


def _doreczenie(
    r: Rachunek,
    odebrano: date | None,
    ostatni: date,
    fikcja: date,
    przepisy: tuple[Podstawa, ...],
    przepisy_zalozone: tuple[Podstawa, ...],
) -> Obliczenie:
    # Odbiór wcześniej albo w dniu fikcji daje dzień odbioru. Bez odbioru albo po fikcji pismo doręczono z fikcją.
    doreczono = odebrano if odebrano is not None and odebrano <= fikcja else fikcja
    r.ustal(
        "doreczono",
        "Dzień doręczenia",
        doreczono,
        "Dzień odbioru, jeżeli nastąpił przed fikcją, w przeciwnym razie dzień fikcji.",
        przepisy,
    )
    # Odbiór po ostatnim dniu okresu przychodzi za późno, bo skutek z upływem okresu już nastąpił.
    r.ustal(
        "zalozone",
        "Doręczenie przyjęte bez odbioru",
        odebrano is None or odebrano > ostatni,
        "Pisma nie odebrano w okresie, więc doręczenie przyjęto z upływem okresu.",
        przepisy_zalozone,
    )
    return r.wynik()


def doreczenie_elektroniczne(r: Rachunek, d: DaneDoreczeniaElektronicznego) -> Obliczenie:
    _sprawdz_odbior(d.odebrano, d.wplynelo, (KAS_35E_10_PKT_1,) if d.sposob is SposobElektroniczny.E_US else ())
    match d.sposob:
        case SposobElektroniczny.E_DORECZENIE:
            if d.nadawca in _OBOWIAZEK_EDOR:
                r.obowiazuje(_OBOWIAZEK_EDOR[d.nadawca], d.wplynelo, jako="obowiazek_elektroniczny")
            termin = r.termin("ordynacja.e_doreczenie_dni", d.wplynelo)
            # Fikcja przypada na dzień po upływie czternastu dni od wpływu, więc przesuwamy termin o jeden dzień.
            jeden_dzien = r.dana("ordynacja.dzien_po_terminie", "Dzień po upływie terminu", Decimal(1), Jednostka.DNI)
            fikcja = r.przesun("fikcja", "Dzień doręczenia z fikcji", termin.dzien, jeden_dzien, (DOR_42_2,))
            return _doreczenie(r, d.odebrano, termin.dzien, fikcja, (DOR_42_2,), (DOR_41_1_PKT_3,))
        case SposobElektroniczny.E_US:
            if not d.obowiazek_konta:
                if d.zgoda is StanZgody.BRAK:
                    raise Odmowa(
                        "ordynacja.e_us_brak_zgody",
                        "Bez zgody na koncie w e-Urzędzie Skarbowym nie da się tam doręczać ani składać pism.",
                        "Sprawdź na koncie dzień wyrażenia zgody i zapisz go.",
                        pole="sposob",
                        przepisy=(KAS_35D_1,),
                    )
                # Zgoda od dnia zdarzenia nie obejmuje pism innych niż generowane automatycznie.
                if d.zgoda is StanZgody.OD_TEGO_DNIA and not d.automatyczne:
                    raise Odmowa(
                        "ordynacja.e_us_przed_zgoda",
                        "Urząd mógł umieścić to pismo najwcześniej dzień po zgodzie.",
                        "Sprawdź daty na koncie.",
                        pole="wplynelo",
                        przepisy=(KAS_35E_4_PKT_2,),
                    )
            # Liczbę dni odbioru czyta fakt `ordynacja.e_us_dni`, a nie stała w kodzie. Liczy się od dnia po umieszczeniu.
            koniec = r.termin("ordynacja.e_us_dni", d.wplynelo, jako="fikcja").dzien
            # W e-US ostatni dzień okresu to dzień fikcji, bo pismo uznaje się za doręczone z jego upływem (pkt 2).
            return _doreczenie(r, d.odebrano, koniec, koniec, (KAS_35E_10_PKT_1,), (KAS_35E_10_PKT_2,))
        case _:
            assert_never(d.sposob)


def doreczenie_papierowe(r: Rachunek, d: DaneDoreczeniaPapierowego) -> Obliczenie:
    _sprawdz_odbior(d.odebrano, d.zdarzenie)
    match d.sposob:
        case SposobPapierowy.DO_RAK | SposobPapierowy.ODMOWA_PRZYJECIA:
            # Pismo wręczone albo odmowa przyjęcia doręcza się tego dnia, więc fikcja nie działa.
            # Odmowa przyjęcia ma podstawę w art. 153, wręczenie pod adresem w art. 148.
            przepisy = (OP_153_2,) if d.sposob is SposobPapierowy.ODMOWA_PRZYJECIA else (OP_148_1,)
            r.ustal("fikcja", "Dzień doręczenia", d.zdarzenie, "Doręczenie w dniu zdarzenia.", przepisy)
            r.ustal("doreczono", "Dzień doręczenia", d.zdarzenie, "Doręczenie w dniu zdarzenia.", przepisy)
            r.ustal("zalozone", "Doręczenie przyjęte bez odbioru", False, "Pismo wręczono lub odmówiono.", przepisy)
            return r.wynik()
        case SposobPapierowy.AWIZO:
            termin = r.termin("ordynacja.awizo_dni", d.zdarzenie)
            r.ustal("fikcja", "Dzień doręczenia z fikcji", termin.dzien, "Koniec 14 dni od awizo.", (OP_150_4,))
            return _doreczenie(r, d.odebrano, termin.dzien, termin.dzien, (OP_150_4,), (OP_150_4,))
        case _:
            assert_never(d.sposob)


def termin_odpowiedzi(r: Rachunek, d: DaneTerminuOdpowiedzi) -> Obliczenie:
    jednostka = Jednostka.DNI if d.jednostka is JednostkaTerminu.DNI else Jednostka.MIESIACE
    ile = r.dana("ordynacja.liczba_terminu_odpowiedzi", "Liczba dni albo miesięcy", Decimal(d.liczba), jednostka)
    koniec = r.przesun("koniec", "Koniec terminu przed dniem wolnym", d.doreczono, ile, (OP_12_5,))
    # Gdy koniec przypada na dzień wolny, termin przechodzi na następny dzień roboczy.
    termin = r.termin("ordynacja.dzien_nastepny_roboczy", dzien_przed(koniec))
    r.ustal("odpowiedz_do", "Ostatni dzień na odpowiedź", termin.dzien, "Dzień roboczy po końcu terminu.", (OP_12_5,))
    return r.wynik()


def zlozenie_e_us(r: Rachunek, d: DaneZlozeniaEus) -> Obliczenie:
    if not d.obowiazek_konta and d.zgoda is StanZgody.BRAK:
        raise Odmowa(
            "ordynacja.e_us_brak_zgody",
            "Bez zgody na koncie w e-Urzędzie Skarbowym nie da się tam doręczać ani składać pism.",
            "Sprawdź na koncie dzień wyrażenia zgody i zapisz go.",
            przepisy=(KAS_35D_1,),
        )
    # Pismo składa się w dniu zarejestrowania w e-US, więc termin porównuje się z tym dniem.
    r.porownaj_dni("w_terminie", "Złożono w terminie", d.zarejestrowano, Relacja.NIE_WIEKSZE, d.termin, (KAS_35D_4,))
    return r.wynik()


DOREZENIE_ELEKTRONICZNE = Wybor(
    "ordynacja.doreczenie_elektroniczne",
    _OD_EDOR,
    (Wiersz(Gdy(), doreczenie_elektroniczne, Okno(_OD_EDOR, None)),),
)

DOREZENIE_PAPIEROWE = Wybor(
    "ordynacja.doreczenie_papierowe",
    _OD_NOWELI,
    (Wiersz(Gdy(), doreczenie_papierowe, Okno(_OD_NOWELI, None)),),
)

TERMIN_ODPOWIEDZI = Wybor(
    "ordynacja.termin_odpowiedzi",
    _OD_NOWELI,
    (Wiersz(Gdy(), termin_odpowiedzi, Okno(_OD_NOWELI, None)),),
)

ZLOZENIE_E_US = Wybor(
    "ordynacja.zlozenie_e_us",
    _OD_NOWELI,
    (Wiersz(Gdy(), zlozenie_e_us, Okno(_OD_NOWELI, None)),),
)
