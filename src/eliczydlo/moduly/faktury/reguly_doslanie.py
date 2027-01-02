"""Reguła terminu dosłania faktury wystawionej offline: do kiedy przesłać ją do KSeF albo czy wystarczy komunikat w środkach przekazu."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.faktury.dane_doslanie import DaneDoslania, KomunikatAwarii, TrybOffline
from eliczydlo.moduly.faktury.podstawy import (
    VAT_106NDA_2,
    VAT_106NF_4,
    VAT_106NF_7,
    VAT_106NG,
    VAT_106NHA_1,
    VAT_106NHA_2,
    VAT_106NH_2,
    VAT_106NH_3_2,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa, Termin
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie

DOSYLKA_NAZWA = "Fakturę trzeba dosłać do KSeF"
TERMIN_NAZWA = "Ostatni dzień dosłania"
W_TERMINIE_NAZWA = "Komunikat zamieszczono przed upływem terminu"


def termin_doslania(r: Rachunek, d: DaneDoslania) -> Obliczenie:
    _sprawdz_kolejnosc(d.kolejne)
    # Kontrola idzie przed liczeniem, żeby zła data komunikatu zawsze dawała odmowę, niezależnie od trybu.
    for i, komunikat in enumerate(d.kolejne):
        _kontroluj(r.dzien, i, komunikat)
    if d.tryb is TrybOffline.AWARIA_CALKOWITA:
        # Przy awarii całkowitej faktury wystawia się poza KSeF, więc nie ma czego dosyłać.
        r.ustal("dosylka_wymagana", DOSYLKA_NAZWA, False, "Przy awarii całkowitej dosyłki nie ma.", (VAT_106NG, VAT_106NF_7))
        return r.wynik()

    granica = _granica_trybu(r, d)
    for i, komunikat in enumerate(d.kolejne):
        w_terminie = _w_terminie(r, i, komunikat, granica)
        if komunikat.srodki_przekazu:
            # Komunikat w środkach przekazu zwalnia z dosyłki, gdy przyszedł w terminie albo dotyczy faktury offline24.
            if w_terminie or d.tryb is TrybOffline.OFFLINE24:
                r.ustal(
                    "dosylka_wymagana",
                    DOSYLKA_NAZWA,
                    False,
                    "Komunikat w środkach przekazu zwalnia z dosyłki.",
                    _podstawy_srodkow(d.tryb),
                )
                return r.wynik()
            # Komunikat po terminie niczego nie zmienia, więc sprawdza się następny.
            continue
        # Bez końca pierwotnej awarii termin jeszcze nie biegnie, więc kolejny komunikat nie może go wyznaczyć.
        if w_terminie and granica is not None:
            granica = _granica_awarii(r, i, komunikat)

    if granica is None:
        raise Odmowa(
            "faktury.przyczyna_trwa",
            "Awaria albo niedostępność KSeF jeszcze trwa, więc terminu dosłania nie da się policzyć.",
            "Wpisz dzień zakończenia, gdy ministerstwo go ogłosi.",
            pole="koniec_przyczyny",
            przepisy=_podstawy_przyczyny(d.tryb),
        )
    r.ustal("dosylka_wymagana", DOSYLKA_NAZWA, True, "Faktura nie jest zwolniona komunikatem z dosyłki.", granica.podstawy)
    r.ustal(
        "termin_doslania",
        TERMIN_NAZWA,
        granica.dzien,
        "Ostatni dzień, w którym trzeba przesłać fakturę do KSeF.",
        granica.podstawy,
    )
    return r.wynik()


def _sprawdz_kolejnosc(kolejne: tuple[KomunikatAwarii, ...]) -> None:
    # Komunikaty idą po kolei, bo każdy zmienia granicę dla następnych. Zła kolejność to błąd wywołania, nie odmowa.
    for poprzedni, nastepny in zip(kolejne, kolejne[1:]):
        if nastepny.zamieszczono < poprzedni.zamieszczono:
            raise ValueError("Komunikaty po wystawieniu muszą być rosnąco po dniu zamieszczenia.")


def _kontroluj(dzien: date, i: int, komunikat: KomunikatAwarii) -> None:
    if komunikat.zamieszczono < dzien:
        raise Odmowa(
            "faktury.komunikat_przed_wystawieniem",
            "Komunikat jest starszy niż faktura.",
            "Popraw datę komunikatu albo tryb faktury.",
            pole=f"kolejne.{i}.zamieszczono",
            przepisy=(VAT_106NHA_1,),
        )
    if komunikat.koniec is not None and komunikat.koniec < komunikat.zamieszczono:
        raise Odmowa(
            "faktury.koniec_przed_poczatkiem",
            "Awaria kończy się przed swoim początkiem.",
            "Popraw daty z komunikatu.",
            pole=f"kolejne.{i}.koniec",
            przepisy=(VAT_106NF_4,),
        )


def _granica_trybu(r: Rachunek, d: DaneDoslania) -> Termin | None:
    match d.tryb:
        case TrybOffline.OFFLINE24:
            return r.termin("faktury.doslanie_offline24", r.dzien)
        case TrybOffline.NIEDOSTEPNOSC:
            if d.koniec_przyczyny is None:
                return None
            return r.termin("faktury.doslanie_niedostepnosc", d.koniec_przyczyny)
        case TrybOffline.AWARIA:
            if d.koniec_przyczyny is None:
                return None
            return r.termin("faktury.doslanie_awaria", d.koniec_przyczyny)
        case TrybOffline.AWARIA_CALKOWITA:
            raise ValueError("Przy awarii całkowitej granica dosłania się nie liczy.")
        case _:
            assert_never(d.tryb)


def _granica_awarii(r: Rachunek, i: int, komunikat: KomunikatAwarii) -> Termin | None:
    # Awaria, która trwa, nie ma końca, więc od niej termin jeszcze nie biegnie.
    if komunikat.koniec is None:
        return None
    return r.termin("faktury.doslanie_awaria", komunikat.koniec, jako=f"termin_awarii.{i}")


def _w_terminie(r: Rachunek, i: int, komunikat: KomunikatAwarii, granica: Termin | None) -> bool:
    if granica is None:
        r.ustal(f"w_terminie.{i}", W_TERMINIE_NAZWA, True, "Granicy jeszcze nie ma, więc komunikat jest w terminie.", ())
        return True
    return r.porownaj_dni(
        f"w_terminie.{i}",
        W_TERMINIE_NAZWA,
        komunikat.zamieszczono,
        Relacja.NIE_WIEKSZE,
        granica.dzien,
        granica.podstawy,
    )


def _podstawy_srodkow(tryb: TrybOffline) -> tuple[Podstawa, ...]:
    match tryb:
        case TrybOffline.OFFLINE24:
            return (VAT_106NHA_2,)
        case TrybOffline.NIEDOSTEPNOSC:
            return (VAT_106NH_3_2,)
        case TrybOffline.AWARIA:
            return (VAT_106NF_7,)
        case TrybOffline.AWARIA_CALKOWITA:
            raise ValueError("Przy awarii całkowitej komunikat w środkach przekazu nie zmienia wyniku.")
        case _:
            assert_never(tryb)


def _podstawy_przyczyny(tryb: TrybOffline) -> tuple[Podstawa, ...]:
    match tryb:
        case TrybOffline.OFFLINE24:
            return (VAT_106NDA_2,)
        case TrybOffline.NIEDOSTEPNOSC:
            return (VAT_106NH_2,)
        case TrybOffline.AWARIA:
            return (VAT_106NF_4,)
        case TrybOffline.AWARIA_CALKOWITA:
            return (VAT_106NG,)
        case _:
            assert_never(tryb)
